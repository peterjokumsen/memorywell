using System.Globalization;
using MemoryWell.Core.Invites;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed class BffCrudService
{
    private const string CreatedAtField = "createdAt";
    private const string HouseholdIdField = "householdId";
    private const string ChronicleIdField = "chronicleId";
    private const string ContributorIdField = "contributorId";
    private const string HouseholdsEntity = "households";
    private const string MemoriesEntity = "memories";
    private const string InvitesEntity = "invites";
    private const string IsPrivateField = "isPrivate";
    private const string IsPrivateSnakeField = "is_private";
    private const string ExpiresAtField = "expiresAt";
    private const string DisplayAliasField = "displayAlias";
    private const string ForbiddenMessage = "Forbidden";
    private const string SetupOperationIdField = "setupOperationId";
    private const string SetupOwnerVersionField = "setupOwnerVersion";
    private static readonly string[] FilterFields =
    [
        HouseholdIdField,
        ChronicleIdField,
        ContributorIdField,
    ];
    private static readonly HashSet<string> InviteProfiles = new(StringComparer.Ordinal)
    {
        InviteToken.TokenHashField,
        "codeHash",
        "code",
        "token",
        "claimedAt",
        "claimedBy",
        ContributorIdField,
        "updatedAt",
    };
    private readonly IBffCosmosStore store;
    private readonly BffAuthorizationService authorization;
    private readonly IMemoryWriter? memoryWriter;
    private readonly BffInstanceOwnerService owners;

    internal IBffCosmosStore Store => store;

    public BffCrudService(
        IBffCosmosStore store,
        BffAuthorizationService? authorization = null,
        IMemoryWriter? memoryWriter = null,
        BffInstanceOwnerService? owners = null
    )
    {
        this.store = store;
        this.authorization = authorization ?? new BffAuthorizationService(store);
        this.memoryWriter = memoryWriter;
        this.owners = owners ?? new BffInstanceOwnerService(store);
    }

    public async Task<BffResult> CollectionAsync(
        AuthenticatedPrincipal? principal,
        string entityName,
        string method,
        IReadOnlyDictionary<string, string> query,
        JObject? body,
        CancellationToken cancellationToken
    )
    {
        if (method == "OPTIONS")
            return new BffResult(204);
        if (!store.IsConfigured)
            return BffResult.Text(503, "Cosmos not configured");
        if (principal is null)
            return BffResult.Text(401, "Unauthorized");

        var entity = BffEntities.Get(entityName);
        if (method == "GET")
            return await GetCollectionAsync(principal, entity, query, cancellationToken);
        if (entityName == HouseholdsEntity && method == "POST")
            return await CreateInitialHouseholdAsync(principal, body, cancellationToken);

        var validation = ValidateRequiredFields(entity, body);
        if (validation is not null)
            return validation;

        query.TryGetValue(HouseholdIdField, out var requestedHouseholdId);
        query.TryGetValue(ChronicleIdField, out var requestedChronicleId);
        var decision = await authorization.AuthorizeAsync(
            principal,
            entityName,
            method,
            requestedHouseholdId,
            body,
            cancellationToken,
            requestedChronicleId
        );
        if (!decision.Allowed)
            return BffResult.Text(decision.StatusCode, decision.Message);

        if (entityName == MemoriesEntity && method == "POST")
        {
            if (memoryWriter is null)
                return BffResult.Text(503, "Memory writer not configured");
            return await CreateMemoryAsync(
                principal,
                body,
                decision.Role,
                memoryWriter,
                cancellationToken
            );
        }

        if (entityName == InvitesEntity && method == "POST")
            return await CreateInviteAsync(principal, body, cancellationToken);

        var created = BuildCreatedDocument(entity, body);
        await store.UpsertAsync(entityName, created, cancellationToken);
        return BffResult.Json(201, created.ToString());
    }

    private enum SetupWriteStatus
    {
        Written,
        NotWritten,
        Uncertain,
        Conflict,
    }

    private sealed record SetupWriteResult(SetupWriteStatus Status, string? Version = null);

    private enum SetupRollbackStatus
    {
        RolledBack,
        Completed,
        NotOwned,
        Incomplete,
        Uncertain,
    }

    private sealed record InitialSetupContext(
        AuthenticatedPrincipal Principal,
        OwnerInitializationStart Start,
        JObject Created,
        JObject Response,
        JObject Contributor,
        string HouseholdId,
        string ContributorId,
        string OperationId
    );

    private async Task<BffResult> CreateInitialHouseholdAsync(
        AuthenticatedPrincipal principal,
        JObject? body,
        CancellationToken cancellationToken
    )
    {
        var householdEntity = BffEntities.Get(HouseholdsEntity);
        var validation = ValidateRequiredFields(householdEntity, body);
        if (validation is not null)
            return validation;

        var start = await owners.TryStartInitializationAsync(principal, cancellationToken);
        if (!start.Started)
            return BffResult.Text(start.StatusCode, start.Message);

        var created = BuildCreatedDocument(householdEntity, body);
        var householdId = created["id"]!.Value<string>()!;
        var contributorId = Uuid5
            .Create($"contributor|{householdId}|{principal.UserId}")
            .ToString();
        var contributor = BuildInitialOwnerContributor(principal, householdId, contributorId);
        var operationId = Guid.NewGuid().ToString("N");
        MarkSetupDocument(created, operationId, start);
        MarkSetupDocument(contributor, operationId, start);

        var response = (JObject)created.DeepClone();
        response.Remove(SetupOperationIdField);
        response.Remove(SetupOwnerVersionField);
        var context = new InitialSetupContext(
            principal,
            start,
            created,
            response,
            contributor,
            householdId,
            contributorId,
            operationId
        );
        return await ExecuteInitialSetupAsync(context, cancellationToken);
    }

    private static JObject BuildInitialOwnerContributor(
        AuthenticatedPrincipal principal,
        string householdId,
        string contributorId
    )
    {
        var now = UtcNowString();
        return new JObject
        {
            ["id"] = contributorId,
            [HouseholdIdField] = householdId,
            ["userId"] = principal.UserId,
            ["identityProvider"] = principal.IdentityProvider,
            ["name"] = string.IsNullOrWhiteSpace(principal.UserDetails)
                ? principal.UserId
                : principal.UserDetails,
            ["role"] = MemoryWellRole.Owner.ToDisplayName(),
            ["status"] = "active",
            [CreatedAtField] = now,
            ["updatedAt"] = now,
        };
    }

    private async Task<BffResult> ExecuteInitialSetupAsync(
        InitialSetupContext context,
        CancellationToken cancellationToken
    )
    {
        SetupWriteResult? householdWrite = null;
        SetupWriteResult? contributorWrite = null;
        try
        {
            var claim = await owners.InspectClaimAsync(
                context.Principal,
                context.Start,
                null,
                null,
                cancellationToken
            );
            if (claim != OwnerInitializationStatus.Active)
                return NonActiveClaimResult(claim);

            householdWrite = await WriteSetupDocumentAsync(
                HouseholdsEntity,
                context.Created,
                context.HouseholdId,
                context.HouseholdId,
                context.OperationId,
                cancellationToken
            );
            cancellationToken.ThrowIfCancellationRequested();
            if (householdWrite.Status == SetupWriteStatus.NotWritten)
            {
                return await RollbackFailureResultAsync(context, householdWrite, null);
            }
            if (householdWrite.Status != SetupWriteStatus.Written)
                return SetupWriteFailureResult(householdWrite.Status);

            claim = await owners.InspectClaimAsync(
                context.Principal,
                context.Start,
                context.HouseholdId,
                context.ContributorId,
                cancellationToken
            );
            if (claim != OwnerInitializationStatus.Active)
                return NonActiveClaimResult(claim);

            contributorWrite = await WriteSetupDocumentAsync(
                "contributors",
                context.Contributor,
                context.ContributorId,
                context.HouseholdId,
                context.OperationId,
                cancellationToken
            );
            cancellationToken.ThrowIfCancellationRequested();
            if (contributorWrite.Status == SetupWriteStatus.NotWritten)
            {
                return await RollbackFailureResultAsync(context, householdWrite, contributorWrite);
            }
            if (contributorWrite.Status != SetupWriteStatus.Written)
                return SetupWriteFailureResult(contributorWrite.Status);

            var completion = await owners.TryCompleteInitializationAsync(
                context.Principal,
                context.Start,
                context.HouseholdId,
                context.ContributorId,
                cancellationToken
            );
            if (completion == OwnerInitializationStatus.Completed)
                return BffResult.Json(201, context.Response.ToString());
            if (completion == OwnerInitializationStatus.Uncertain)
                return BffResult.Text(500, SetupRepairMessage);
            if (completion == OwnerInitializationStatus.ClaimLost)
                return BffResult.Text(409, SetupClaimChangedMessage);
            return await RollbackFailureResultAsync(context, householdWrite, contributorWrite);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            await RollbackInitialHouseholdAsync(context, householdWrite, contributorWrite);
            throw;
        }
        catch (Exception)
        {
            return await RollbackFailureResultAsync(context, householdWrite, contributorWrite);
        }
    }

    private const string SetupNoChangesMessage =
        "We could not create the initial household. No changes were kept.";

    private const string SetupRepairMessage =
        "We could not create the initial household. Some changes may need operator repair.";

    private const string SetupClaimChangedMessage =
        "Owner initialization changed or was recovered. Existing changes were preserved.";

    private static BffResult NonActiveClaimResult(OwnerInitializationStatus status)
    {
        if (status == OwnerInitializationStatus.Uncertain)
            return BffResult.Text(500, SetupRepairMessage);
        return BffResult.Text(409, SetupClaimChangedMessage);
    }

    private static BffResult SetupWriteFailureResult(SetupWriteStatus status)
    {
        if (status == SetupWriteStatus.Uncertain)
            return BffResult.Text(500, SetupRepairMessage);
        return BffResult.Text(409, SetupClaimChangedMessage);
    }

    private async Task<BffResult> RollbackFailureResultAsync(
        InitialSetupContext context,
        SetupWriteResult? householdWrite,
        SetupWriteResult? contributorWrite
    )
    {
        var rollback = await RollbackInitialHouseholdAsync(
            context,
            householdWrite,
            contributorWrite
        );
        if (rollback == SetupRollbackStatus.Completed)
            return BffResult.Json(201, context.Response.ToString());
        if (rollback == SetupRollbackStatus.RolledBack)
            return BffResult.Text(500, SetupNoChangesMessage);
        if (rollback == SetupRollbackStatus.NotOwned)
            return BffResult.Text(409, SetupClaimChangedMessage);
        return BffResult.Text(500, SetupRepairMessage);
    }

    private async Task<SetupRollbackStatus> RollbackInitialHouseholdAsync(
        InitialSetupContext context,
        SetupWriteResult? householdWrite,
        SetupWriteResult? contributorWrite
    )
    {
        var ownerRollback = await owners.TryRollbackInitializationAsync(
            context.Principal,
            context.Start,
            context.HouseholdId,
            context.ContributorId,
            CancellationToken.None
        );
        if (ownerRollback == OwnerInitializationStatus.Completed)
            return SetupRollbackStatus.Completed;
        if (ownerRollback == OwnerInitializationStatus.Uncertain)
            return SetupRollbackStatus.Uncertain;
        if (ownerRollback != OwnerInitializationStatus.RolledBack)
            return SetupRollbackStatus.NotOwned;

        var contributorRemoved = true;
        if (contributorWrite is { Status: SetupWriteStatus.Written })
        {
            contributorRemoved = await DeleteOperationDocumentAsync(
                "contributors",
                context.ContributorId,
                context.HouseholdId,
                context.OperationId,
                contributorWrite.Version
            );
        }
        var householdRemoved = true;
        if (householdWrite is { Status: SetupWriteStatus.Written })
        {
            householdRemoved = await DeleteOperationDocumentAsync(
                HouseholdsEntity,
                context.HouseholdId,
                context.HouseholdId,
                context.OperationId,
                householdWrite.Version
            );
        }
        return contributorRemoved && householdRemoved
            ? SetupRollbackStatus.RolledBack
            : SetupRollbackStatus.Incomplete;
    }

    private async Task<SetupWriteResult> WriteSetupDocumentAsync(
        string entity,
        JObject document,
        string id,
        string partitionKey,
        string operationId,
        CancellationToken cancellationToken
    )
    {
        try
        {
            await store.UpsertAsync(entity, document, cancellationToken);
        }
        catch (Exception)
        {
            return await ReconcileSetupDocumentAsync(
                entity,
                id,
                partitionKey,
                operationId,
                CancellationToken.None
            );
        }
        try
        {
            var current = await store.FindVersionedAsync(
                entity,
                id,
                partitionKey,
                CancellationToken.None
            );
            if (current is null)
                return new SetupWriteResult(SetupWriteStatus.Written);
            if (!MatchesSetupOperation(current.Document, operationId))
                return new SetupWriteResult(SetupWriteStatus.Conflict);
            return new SetupWriteResult(SetupWriteStatus.Written, current.Version);
        }
        catch (Exception)
        {
            return new SetupWriteResult(SetupWriteStatus.Written);
        }
    }

    private async Task<SetupWriteResult> ReconcileSetupDocumentAsync(
        string entity,
        string id,
        string partitionKey,
        string operationId,
        CancellationToken cancellationToken
    )
    {
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(entity, id, partitionKey, cancellationToken);
        }
        catch (Exception)
        {
            return new SetupWriteResult(SetupWriteStatus.Uncertain);
        }
        if (current is null)
            return new SetupWriteResult(SetupWriteStatus.NotWritten);
        if (!MatchesSetupOperation(current.Document, operationId))
            return new SetupWriteResult(SetupWriteStatus.Conflict);
        return new SetupWriteResult(SetupWriteStatus.Written, current.Version);
    }

    private async Task<bool> DeleteOperationDocumentAsync(
        string entity,
        string id,
        string partitionKey,
        string operationId,
        string? expectedVersion
    )
    {
        if (string.IsNullOrWhiteSpace(expectedVersion))
            return false;
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(
                entity,
                id,
                partitionKey,
                CancellationToken.None
            );
        }
        catch (Exception)
        {
            return false;
        }
        if (current is null)
            return true;
        if (
            !MatchesSetupOperation(current.Document, operationId)
            || !string.Equals(current.Version, expectedVersion, StringComparison.Ordinal)
        )
        {
            return false;
        }
        try
        {
            return await store.DeleteIfVersionAsync(
                entity,
                id,
                partitionKey,
                current.Version,
                CancellationToken.None
            );
        }
        catch (Exception)
        {
            return false;
        }
    }

    private static void MarkSetupDocument(
        JObject document,
        string operationId,
        OwnerInitializationStart start
    )
    {
        document[SetupOperationIdField] = operationId;
        document[SetupOwnerVersionField] = start.OwnerVersion;
    }

    private static bool MatchesSetupOperation(JObject document, string operationId) =>
        string.Equals(
            document[SetupOperationIdField]?.Value<string>(),
            operationId,
            StringComparison.Ordinal
        );

    private async Task<BffResult> CreateInviteAsync(
        AuthenticatedPrincipal principal,
        JObject? body,
        CancellationToken cancellationToken
    )
    {
        body ??= new JObject();
        var roleRaw =
            body["role"]?.Type == JTokenType.String ? body["role"]!.Value<string>() : null;
        var role = string.IsNullOrWhiteSpace(roleRaw)
            ? MemoryWellRole.FullContributor
            : MemoryWellRoleExtensions.Parse(roleRaw);
        if (role is null)
            return BffResult.Text(400, "Invalid role");

        var expiresRaw =
            body[ExpiresAtField]?.Type == JTokenType.String
                ? body[ExpiresAtField]!.Value<string>()
                : null;
        if (
            !InviteToken.TryResolveExpiry(
                expiresRaw,
                DateTimeOffset.UtcNow,
                out _,
                out var expiresAt
            )
        )
            return BffResult.Text(400, "Invalid expiresAt");

        var created = new JObject
        {
            ["id"] = Guid.NewGuid().ToString(),
            [CreatedAtField] = UtcNowString(),
            [HouseholdIdField] = body[HouseholdIdField]?.DeepClone(),
            ["status"] = "pending",
            ["role"] = role.Value.ToDisplayName(),
            [ExpiresAtField] = expiresAt,
            ["createdBy"] = principal.UserId,
        };
        foreach (
            var pair in body.Properties()
                .Where(pair =>
                    pair.Name
                        is not (
                            "id"
                            or CreatedAtField
                            or HouseholdIdField
                            or "status"
                            or "role"
                            or ExpiresAtField
                            or "createdBy"
                        )
                    && !InviteProfiles.Contains(pair.Name)
                )
        )
        {
            created[pair.Name] = pair.Value?.DeepClone();
        }
        if (created["canonicalRelation"]?.Type == JTokenType.String)
        {
            created["canonicalRelation"] = created["canonicalRelation"]!.Value<string>()?.Trim()
                ?? "";
        }
        if (created[DisplayAliasField]?.Type == JTokenType.String)
        {
            var displayAlias = created[DisplayAliasField]!.Value<string>()?.Trim();
            if (string.IsNullOrWhiteSpace(displayAlias))
                created.Remove(DisplayAliasField);
            else
                created[DisplayAliasField] = displayAlias;
        }
        var token = InviteToken.Generate();
        created[InviteToken.TokenHashField] = InviteToken.Hash(token);
        await store.UpsertAsync(InvitesEntity, created, cancellationToken);
        var response = SanitizeInviteDocument(created);
        response["token"] = token;
        return BffResult.Json(201, response.ToString());
    }

    private static JObject SanitizeInviteDocument(JObject document)
    {
        var sanitized = (JObject)document.DeepClone();
        sanitized.Remove(InviteToken.TokenHashField);
        sanitized.Remove("codeHash");
        sanitized.Remove("code");
        sanitized.Remove("token");
        return sanitized;
    }

    private async Task<BffResult> CreateMemoryAsync(
        AuthenticatedPrincipal principal,
        JObject? body,
        MemoryWellRole? role,
        IMemoryWriter writer,
        CancellationToken cancellationToken
    )
    {
        body ??= new JObject();
        var isPrivate = ReadBool(body, IsPrivateField)
            ?? ReadBool(body, IsPrivateSnakeField)
            ?? false;
        if (isPrivate && role != MemoryWellRole.Owner)
            return BffResult.Text(403, ForbiddenMessage);
        var chronicleId = ReadString(body, "chronicleId") ?? ReadString(body, "chronicle_id");
        if (string.IsNullOrWhiteSpace(chronicleId))
            return BffResult.Text(400, "Missing chronicleId");

        var householdId = ReadString(body, "householdId") ?? ReadString(body, "household_id");
        if (string.IsNullOrWhiteSpace(householdId))
        {
            var chronicle = await store.FindAsync(
                "chronicles",
                chronicleId,
                null,
                cancellationToken
            );
            householdId = chronicle?[HouseholdIdField]?.Value<string>();
        }

        var contributorId = ReadString(body, ContributorIdField)
            ?? ReadString(body, "contributor_id")
            ?? principal.UserId;
        var alias = ReadString(body, "alias")
            ?? ReadString(body, "authorAlias")
            ?? ReadString(body, "aliasAtWriteTime")
            ?? "";
        var text = ReadString(body, "text") ?? ReadString(body, "body") ?? "";
        var saved = await writer.ProcessAsync(
            new MemoryWriteRequest(
                chronicleId,
                contributorId,
                alias,
                text,
                HouseholdId: householdId,
                Date: ReadString(body, "date"),
                Topic: ReadString(body, "topic"),
                Milestone: ReadString(body, "milestone") ?? ReadString(body, "milestoneChapter"),
                AliasChangeRequested: body["aliasChangeRequested"]?.Value<bool>() ?? false,
                RequestedAlias: ReadString(body, "requestedAlias"),
                AuthorName: ReadString(body, "authorName"),
                AuthorRelation: ReadString(body, "authorRelation"),
                PromptId: ReadString(body, "promptId"),
                ParentMemoryId: ReadString(body, "parentMemoryId"),
                TurnCount: body["turnCount"]?.Value<int>() ?? 0,
                ConversationId: ReadString(body, "conversationId"),
                IsPrivate: isPrivate
            ),
            cancellationToken
        );
        return BffResult.Json(201, JObject.FromObject(saved).ToString());
    }

    private static string? ReadString(JObject body, string property) =>
        body[property]?.Type == JTokenType.String ? body[property]!.Value<string>() : null;

    private static bool? ReadBool(JObject body, string property) =>
        body[property]?.Type == JTokenType.Boolean ? body[property]!.Value<bool>() : null;

    private async Task<BffResult> GetCollectionAsync(
        AuthenticatedPrincipal principal,
        EntityDefinition entity,
        IReadOnlyDictionary<string, string> query,
        CancellationToken cancellationToken
    )
    {
        query.TryGetValue(HouseholdIdField, out var requestedHouseholdId);
        query.TryGetValue(ChronicleIdField, out var scopedChronicleId);
        if (entity.Name == HouseholdsEntity)
            return await GetHouseholdsAsync(
                principal,
                query,
                requestedHouseholdId,
                cancellationToken
            );

        var decision = await authorization.AuthorizeAsync(
            principal,
            entity.Name,
            "GET",
            requestedHouseholdId,
            null,
            cancellationToken,
            scopedChronicleId
        );
        if (!decision.Allowed)
            return BffResult.Text(decision.StatusCode, decision.Message);

        var householdId = await authorization.ResolveHouseholdIdForQueryAsync(
            requestedHouseholdId,
            scopedChronicleId,
            cancellationToken
        );
        var filters = FilterFields
            .Where(field => query.TryGetValue(field, out var value) && !string.IsNullOrEmpty(value))
            .ToDictionary(field => field, field => query[field]);
        IReadOnlyList<JObject> documents;
        if (entity.Name == MemoriesEntity && !string.IsNullOrWhiteSpace(householdId))
        {
            documents = await ListHouseholdMemoriesAsync(householdId, query, cancellationToken);
        }
        else
        {
            documents = await store.ListAsync(entity.Name, filters, cancellationToken);
        }
        if (
            !query.TryGetValue("includeDeleted", out var includeDeleted)
            || includeDeleted != "true"
        )
            documents = documents.Where(document => !IsDeleted(document)).ToArray();

        documents = await FilterVisibleAsync(principal, entity, documents, cancellationToken);
        if (entity.Name == MemoriesEntity)
        {
            var paged = ApplyMemoryPaging(documents, query);
            if (paged.Error is not null)
                return BffResult.Text(400, paged.Error);
            documents = paged.Documents;
        }
        if (entity.Name == InvitesEntity)
            documents = documents.Select(SanitizeInviteDocument).ToArray();
        return BffResult.Json(200, JsonConvert.SerializeObject(documents));
    }

    private async Task<BffResult> GetHouseholdsAsync(
        AuthenticatedPrincipal principal,
        IReadOnlyDictionary<string, string> query,
        string? requestedHouseholdId,
        CancellationToken cancellationToken
    )
    {
        var memberships = await authorization.ResolveMembershipsAsync(principal, cancellationToken);
        var permitted = memberships
            .Select(membership => membership.HouseholdId)
            .ToHashSet(StringComparer.Ordinal);
        if (
            !string.IsNullOrWhiteSpace(requestedHouseholdId)
            && !permitted.Contains(requestedHouseholdId)
        )
            return BffResult.Text(403, ForbiddenMessage);

        var includeDeleted =
            query.TryGetValue("includeDeleted", out var includeDeletedValue)
            && includeDeletedValue == "true";
        var households = await store.ListAsync(
            HouseholdsEntity,
            new Dictionary<string, string>(),
            cancellationToken
        );
        var visible = households
            .Where(household =>
            {
                var id = household["id"]?.Value<string>() ?? "";
                return permitted.Contains(id)
                    && (
                        string.IsNullOrWhiteSpace(requestedHouseholdId)
                        || id == requestedHouseholdId
                    )
                    && (includeDeleted || !IsDeleted(household));
            })
            .ToArray();
        return BffResult.Json(200, JsonConvert.SerializeObject(visible));
    }

    private async Task<IReadOnlyList<JObject>> ListHouseholdMemoriesAsync(
        string householdId,
        IReadOnlyDictionary<string, string> query,
        CancellationToken cancellationToken
    )
    {
        var requestedChronicle =
            query.TryGetValue(ChronicleIdField, out var chronicleFilter)
            && !string.IsNullOrWhiteSpace(chronicleFilter)
                ? chronicleFilter
                : null;
        var chronicleIds = await LoadHouseholdChronicleIdsAsync(
            householdId,
            requestedChronicle,
            cancellationToken
        );
        var documents = new Dictionary<string, JObject>(StringComparer.Ordinal);
        await AddChronicleMemoriesAsync(chronicleIds, documents, cancellationToken);
        await AddDirectHouseholdMemoriesAsync(
            householdId,
            requestedChronicle,
            documents,
            cancellationToken
        );
        return FilterMemoriesByContributor(query, documents.Values);
    }

    private async Task<IReadOnlyList<string>> LoadHouseholdChronicleIdsAsync(
        string householdId,
        string? requestedChronicle,
        CancellationToken cancellationToken
    )
    {
        var chronicles = await store.ListAsync(
            "chronicles",
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken
        );
        return chronicles
            .Select(chronicle => chronicle["id"]?.Value<string>())
            .Where(id => !string.IsNullOrWhiteSpace(id))
            .Where(id => requestedChronicle is null || id == requestedChronicle)
            .Select(id => id!)
            .Distinct(StringComparer.Ordinal)
            .ToArray();
    }

    private async Task AddChronicleMemoriesAsync(
        IReadOnlyList<string> chronicleIds,
        Dictionary<string, JObject> documents,
        CancellationToken cancellationToken
    )
    {
        foreach (var chronicleId in chronicleIds)
        {
            var items = await store.ListAsync(
                MemoriesEntity,
                new Dictionary<string, string> { [ChronicleIdField] = chronicleId },
                cancellationToken
            );
            AddMemoriesById(items, documents);
        }
    }

    private async Task AddDirectHouseholdMemoriesAsync(
        string householdId,
        string? requestedChronicle,
        Dictionary<string, JObject> documents,
        CancellationToken cancellationToken
    )
    {
        var direct = await store.ListAsync(
            MemoriesEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken
        );
        var matching = direct.Where(item =>
            requestedChronicle is null
            || string.Equals(
                item[ChronicleIdField]?.Value<string>(),
                requestedChronicle,
                StringComparison.Ordinal
            )
        );
        AddMemoriesById(matching, documents);
    }

    private static void AddMemoriesById(
        IEnumerable<JObject> items,
        Dictionary<string, JObject> documents
    )
    {
        foreach (var item in items)
        {
            var id = item["id"]?.Value<string>();
            if (!string.IsNullOrWhiteSpace(id))
                documents[id] = item;
        }
    }

    private static JObject[] FilterMemoriesByContributor(
        IReadOnlyDictionary<string, string> query,
        IEnumerable<JObject> documents
    )
    {
        if (
            query.TryGetValue(ContributorIdField, out var contributorId)
            && !string.IsNullOrWhiteSpace(contributorId)
        )
        {
            return documents
                .Where(item => item[ContributorIdField]?.Value<string>() == contributorId)
                .ToArray();
        }
        return documents.ToArray();
    }

    private static (IReadOnlyList<JObject> Documents, string? Error) ApplyMemoryPaging(
        IReadOnlyList<JObject> documents,
        IReadOnlyDictionary<string, string> query
    )
    {
        IEnumerable<JObject> result = documents;
        if (query.TryGetValue("since", out var since) && !string.IsNullOrWhiteSpace(since))
        {
            if (
                !DateTimeOffset.TryParse(
                    since,
                    CultureInfo.InvariantCulture,
                    DateTimeStyles.AssumeUniversal,
                    out var sinceTime
                )
            )
            {
                if (!DateOnly.TryParse(since, CultureInfo.InvariantCulture, out var sinceDate))
                    return ([], "Invalid since");
                sinceTime = new DateTimeOffset(
                    sinceDate.ToDateTime(TimeOnly.MinValue),
                    TimeSpan.Zero
                );
            }
            result = result.Where(document => MemoryTimestamp(document) >= sinceTime);
        }

        var sorted = result
            .OrderByDescending(MemoryTimestamp)
            .ThenByDescending(
                document => document["id"]?.Value<string>() ?? "",
                StringComparer.Ordinal
            )
            .ToArray();

        var offset = 0;
        if (
            query.TryGetValue("offset", out var offsetValue)
            && !string.IsNullOrWhiteSpace(offsetValue)
            && (
                !int.TryParse(
                    offsetValue,
                    NumberStyles.None,
                    CultureInfo.InvariantCulture,
                    out offset
                )
                || offset < 0
            )
        )
        {
            return ([], "Invalid offset");
        }

        var limit = int.MaxValue;
        if (
            query.TryGetValue("limit", out var limitValue)
            && !string.IsNullOrWhiteSpace(limitValue)
            && (
                !int.TryParse(
                    limitValue,
                    NumberStyles.None,
                    CultureInfo.InvariantCulture,
                    out limit
                )
                || limit <= 0
            )
        )
        {
            return ([], "Invalid limit");
        }

        return (sorted.Skip(offset).Take(limit).ToArray(), null);
    }

    private static DateTimeOffset MemoryTimestamp(JObject document)
    {
        var createdAt = document["createdAt"]?.Value<string>();
        if (
            !string.IsNullOrWhiteSpace(createdAt)
            && DateTimeOffset.TryParse(
                createdAt,
                CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal,
                out var created
            )
        )
        {
            return created;
        }
        var date = document["date"]?.Value<string>();
        if (
            !string.IsNullOrWhiteSpace(date)
            && DateTimeOffset.TryParse(
                date,
                CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal,
                out var parsed
            )
        )
        {
            return parsed;
        }
        return DateTimeOffset.MinValue;
    }

    private async Task<IReadOnlyList<JObject>> FilterVisibleAsync(
        AuthenticatedPrincipal principal,
        EntityDefinition entity,
        IReadOnlyList<JObject> documents,
        CancellationToken cancellationToken
    )
    {
        var visible = new List<JObject>();
        foreach (var document in documents)
        {
            if (
                await authorization.CanReadDocumentAsync(
                    principal,
                    entity.Name,
                    document,
                    cancellationToken
                )
            )
                visible.Add(document);
        }

        return visible;
    }

    private static BffResult? ValidateRequiredFields(EntityDefinition entity, JObject? body)
    {
        body ??= new JObject();
        foreach (var field in entity.RequiredFields)
        {
            var value = body[field];
            var missing =
                value is null
                || value.Type == JTokenType.Null
                || (
                    value.Type == JTokenType.String
                    && string.IsNullOrWhiteSpace(value.Value<string>())
                );
            if (missing)
                return BffResult.Text(400, $"Missing {field}");
        }

        return null;
    }

    private static JObject BuildCreatedDocument(EntityDefinition entity, JObject? body)
    {
        body ??= new JObject();
        var created = new JObject
        {
            ["id"] = Guid.NewGuid().ToString(),
            [CreatedAtField] = UtcNowString(),
        };
        foreach (var pair in entity.Defaults)
            created[pair.Key] = pair.Value is null
                ? JValue.CreateNull()
                : JToken.FromObject(pair.Value);
        foreach (
            var pair in body.Properties().Where(pair => pair.Name is not ("id" or CreatedAtField))
        )
            created[pair.Name] = pair.Value?.DeepClone();

        return created;
    }

    public async Task<BffResult> ItemAsync(
        AuthenticatedPrincipal? principal,
        string entityName,
        string id,
        string method,
        IReadOnlyDictionary<string, string> query,
        JObject? body,
        CancellationToken cancellationToken
    )
    {
        if (method == "OPTIONS")
            return new BffResult(204);
        if (!store.IsConfigured)
            return BffResult.Text(503, "Cosmos not configured");
        if (principal is null)
            return BffResult.Text(401, "Unauthorized");

        var entity = BffEntities.Get(entityName);
        query.TryGetValue(HouseholdIdField, out var householdId);
        query.TryGetValue(ChronicleIdField, out var chronicleId);
        var partitionKey = householdId ?? chronicleId;

        if (method == "GET")
            return await GetItemAsync(
                principal,
                entityName,
                id,
                partitionKey,
                query,
                cancellationToken
            );

        var existing = await store.FindAsync(entityName, id, null, cancellationToken);
        if (existing is null)
            return await MissingItemAsync(
                principal,
                entityName,
                method,
                householdId,
                body,
                cancellationToken
            );

        var decision = await authorization.AuthorizeAsync(
            principal,
            entityName,
            method,
            householdId,
            existing,
            cancellationToken,
            chronicleId
        );
        if (!decision.Allowed)
            return BffResult.Text(decision.StatusCode, decision.Message);

        if (method == "DELETE")
            return await DeleteItemAsync(entityName, existing, cancellationToken);

        body ??= new JObject();
        var bodyResult = await AuthorizeBodyAsync(
            principal,
            entityName,
            method,
            existing,
            body,
            decision.Role,
            cancellationToken
        );
        if (bodyResult is not null)
            return bodyResult;

        if (method == "PUT")
            return await PutItemAsync(entityName, id, entity, body, existing, cancellationToken);

        foreach (
            var pair in body.Properties()
                .Where(pair =>
                    pair.Name is not ("id" or CreatedAtField)
                    && !(entityName == InvitesEntity && InviteProfiles.Contains(pair.Name))
                )
        )
            existing[pair.Name] = pair.Value?.DeepClone();

        await store.UpsertAsync(entityName, existing, cancellationToken);
        return BffResult.Json(
            200,
            (entityName == InvitesEntity ? SanitizeInviteDocument(existing) : existing).ToString()
        );
    }

    private async Task<BffResult> MissingItemAsync(
        AuthenticatedPrincipal principal,
        string entityName,
        string method,
        string? householdId,
        JObject? body,
        CancellationToken cancellationToken
    )
    {
        var decision = await authorization.AuthorizeAsync(
            principal,
            entityName,
            method,
            householdId,
            body,
            cancellationToken
        );
        if (!decision.Allowed)
            return BffResult.Text(decision.StatusCode, decision.Message);
        return BffResult.Text(404, "Not found");
    }

    private async Task<BffResult?> AuthorizeBodyAsync(
        AuthenticatedPrincipal principal,
        string entityName,
        string method,
        JObject existing,
        JObject body,
        MemoryWellRole? role,
        CancellationToken cancellationToken
    )
    {
        if (HasScopeChange(existing, body))
            return BffResult.Text(403, ForbiddenMessage);
        var scopeFailure = await AuthorizeBodyScopeAsync(
            principal,
            entityName,
            method,
            body,
            cancellationToken
        );
        if (scopeFailure is not null)
            return scopeFailure;
        return NormalizeMemoryPrivacy(entityName, body, role);
    }

    private async Task<BffResult?> AuthorizeBodyScopeAsync(
        AuthenticatedPrincipal principal,
        string entityName,
        string method,
        JObject body,
        CancellationToken cancellationToken
    )
    {
        if (body[HouseholdIdField] is null && body[ChronicleIdField] is null)
            return null;
        var bodyDecision = await authorization.AuthorizeAsync(
            principal,
            entityName,
            method,
            ReadOptionalString(body, HouseholdIdField),
            body,
            cancellationToken,
            ReadOptionalString(body, ChronicleIdField)
        );
        return bodyDecision.Allowed
            ? null
            : BffResult.Text(bodyDecision.StatusCode, bodyDecision.Message);
    }

    private static string? ReadOptionalString(JObject document, string field) =>
        document[field]?.Type == JTokenType.String ? document[field]!.Value<string>() : null;

    private static BffResult? NormalizeMemoryPrivacy(
        string entityName,
        JObject body,
        MemoryWellRole? role
    )
    {
        if (entityName != MemoriesEntity)
            return null;
        var camelPrivate = body[IsPrivateField]?.Type == JTokenType.Boolean;
        var snakePrivate = body[IsPrivateSnakeField]?.Type == JTokenType.Boolean;
        if (!camelPrivate && !snakePrivate)
            return null;
        if (role != MemoryWellRole.Owner)
            return BffResult.Text(403, ForbiddenMessage);
        if (snakePrivate && body[IsPrivateField] is null)
            body[IsPrivateField] = body[IsPrivateSnakeField]!.DeepClone();
        return null;
    }

    private static bool HasScopeChange(JObject existing, JObject body)
    {
        foreach (var field in new[] { HouseholdIdField, ChronicleIdField })
        {
            if (body[field] is null)
                continue;
            var existingValue = ReadOptionalString(existing, field);
            var bodyValue = ReadOptionalString(body, field);
            if (!string.Equals(existingValue, bodyValue, StringComparison.Ordinal))
                return true;
        }
        return false;
    }

    private async Task<BffResult> GetItemAsync(
        AuthenticatedPrincipal principal,
        string entityName,
        string id,
        string? partitionKey,
        IReadOnlyDictionary<string, string> query,
        CancellationToken cancellationToken
    )
    {
        var document = await store.FindAsync(entityName, id, partitionKey, cancellationToken);
        query.TryGetValue(HouseholdIdField, out var householdId);
        query.TryGetValue(ChronicleIdField, out var chronicleId);
        if (string.IsNullOrWhiteSpace(householdId) && entityName == HouseholdsEntity)
            householdId = id;
        var decision = await authorization.AuthorizeAsync(
            principal,
            entityName,
            "GET",
            householdId,
            document,
            cancellationToken,
            chronicleId
        );
        if (!decision.Allowed)
            return BffResult.Text(decision.StatusCode, decision.Message);
        if (document is null || (IsDeleted(document) && !IncludeDeleted(query)))
            return BffResult.Text(404, "Not found");
        var result = entityName == InvitesEntity ? SanitizeInviteDocument(document) : document;
        return BffResult.Json(200, result.ToString());
    }

    private async Task<BffResult> DeleteItemAsync(
        string entityName,
        JObject existing,
        CancellationToken cancellationToken
    )
    {
        existing["deletedAt"] = UtcNowString();
        existing["isDeleted"] = true;
        await store.UpsertAsync(entityName, existing, cancellationToken);
        return new BffResult(204);
    }

    private async Task<BffResult> PutItemAsync(
        string entityName,
        string id,
        EntityDefinition entity,
        JObject body,
        JObject existing,
        CancellationToken cancellationToken
    )
    {
        var replacement = new JObject
        {
            ["id"] = id,
            [CreatedAtField] = existing[CreatedAtField]?.DeepClone()
                ?? JValue.CreateString(UtcNowString()),
        };
        foreach (
            var pair in body.Properties()
                .Where(pair =>
                    pair.Name is not ("id" or CreatedAtField)
                    && !(entityName == InvitesEntity && InviteProfiles.Contains(pair.Name))
                )
        )
            replacement[pair.Name] = pair.Value?.DeepClone();

        if (entityName == InvitesEntity && existing[InviteToken.TokenHashField] is not null)
            replacement[InviteToken.TokenHashField] = existing[
                InviteToken.TokenHashField
            ]!.DeepClone();

        if (entity.PartitionKeyField != "id" && replacement[entity.PartitionKeyField] is null)
            replacement[entity.PartitionKeyField] = existing[entity.PartitionKeyField]?.DeepClone();

        await store.UpsertAsync(entityName, replacement, cancellationToken);
        var response =
            entityName == InvitesEntity ? SanitizeInviteDocument(replacement) : replacement;
        return BffResult.Json(200, response.ToString());
    }

    public static bool IsDeleted(JObject document) =>
        IsTruthy(document["isDeleted"]) || IsTruthy(document["deletedAt"]);

    private static bool IncludeDeleted(IReadOnlyDictionary<string, string> query) =>
        query.TryGetValue("includeDeleted", out var includeDeleted) && includeDeleted == "true";

    private static string UtcNowString() =>
        DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'", CultureInfo.InvariantCulture);

    private static bool IsTruthy(JToken? value) =>
        value?.Type switch
        {
            JTokenType.Boolean => value.Value<bool>(),
            JTokenType.Integer => value.Value<long>() != 0,
            JTokenType.Float => value.Value<double>() != 0,
            JTokenType.String => !string.IsNullOrEmpty(value.Value<string>()),
            JTokenType.Array => value.HasValues,
            JTokenType.Object => value.HasValues,
            _ => false,
        };
}
