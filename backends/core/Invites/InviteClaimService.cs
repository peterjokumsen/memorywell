using System.Collections.Concurrent;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Invites;

public sealed record InviteClaimResult(
    int StatusCode,
    string? Error = null,
    JObject? Document = null,
    int? RetryAfterSeconds = null
)
{
    public bool Succeeded => StatusCode is >= 200 and < 300 && Document is not null;
}

/// <summary>
/// Validates and claims single-use household invite tokens. A successful claim
/// atomically marks the invite claimed, creates or updates the contributor
/// membership with the selected role and display alias, records alias history,
/// and emits invite/alias domain events without ever logging token material.
/// </summary>
public sealed class InviteClaimService(
    IDocumentStore documents,
    IEventPublisher events,
    InviteClaimRateLimiter? rateLimiter = null,
    ILogger<InviteClaimService>? logger = null,
    TimeProvider? timeProvider = null
)
{
    private const string InvitesEntity = "invites";
    private const string ContributorsEntity = "contributors";
    private const string ChroniclesEntity = "chronicles";
    private const string AliasHistoryEntity = "aliasHistory";
    private const string HouseholdIdField = "householdId";
    private const string ChronicleIdField = "chronicleId";
    private const string ContributorIdField = "contributorId";
    private const string StatusField = "status";
    private const string PendingStatus = "pending";
    private const string ClaimedStatus = "claimed";
    private const string RevokedStatus = "revoked";
    private const string ClaimedAtField = "claimedAt";
    private const string ClaimedByField = "claimedBy";
    private const string CreatedAtField = "createdAt";
    private const string UpdatedAtField = "updatedAt";
    private const string ExpiresAtField = "expiresAt";
    private const string RoleField = "role";
    private const string CadenceField = "cadence";
    private const string CanonicalRelationField = "canonicalRelation";
    private const string DisplayAliasField = "displayAlias";
    private const string IdField = "id";
    private const string CodeHashField = "codeHash";
    private const string CodeField = "code";
    private const string TokenField = "token";
    private const string MonthlyCadence = "monthly";
    private const string RelationField = "relation";
    private const string InvalidTokenMessage = "Invalid invite token.";
    private const string LegacyFallbackKey = "*";
    private const int RollbackAttempts = 3;

    private readonly InviteClaimRateLimiter _rateLimiter = rateLimiter
        ?? new InviteClaimRateLimiter();
    private readonly TimeProvider _timeProvider = timeProvider ?? TimeProvider.System;
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _claimLocks = new(
        StringComparer.Ordinal
    );

    private sealed record ClaimContext(
        AuthenticatedPrincipal Principal,
        string InviteId,
        string HouseholdId,
        MemoryWellRole Role,
        string SelectedAlias,
        string[] ChronicleIds,
        DateTimeOffset Now
    )
    {
        public string NowIso => Now.ToString("O");
    }

    private sealed record ClaimWriteOutcome(
        InviteClaimResult? Failure,
        string ContributorId,
        JObject UpdatedInvite
    );

    public async Task<InviteClaimResult> ClaimAsync(
        AuthenticatedPrincipal? principal,
        string? token,
        string? displayAlias,
        CancellationToken cancellationToken = default
    )
    {
        if (!documents.IsConfigured)
            return new InviteClaimResult(503, "Invite service is not configured.");
        if (principal is null || string.IsNullOrWhiteSpace(principal.UserId))
            return new InviteClaimResult(401, "Unauthorized.");

        var normalizedToken = InviteToken.Normalize(token);
        if (normalizedToken is null)
        {
            logger?.LogWarning("invite claim rejected: reason=missing-or-invalid-token");
            return new InviteClaimResult(400, "Missing invite token.");
        }

        var rateKey = principal.UserId.Trim();
        if (!_rateLimiter.TryAcquire(rateKey, out var retryAfter))
        {
            logger?.LogWarning("invite claim rejected: reason=rate-limited");
            return new InviteClaimResult(
                429,
                "Too many invite claim attempts. Please try again later.",
                RetryAfterSeconds: Math.Max(1, (int)Math.Ceiling(retryAfter.TotalSeconds))
            );
        }

        JObject? invite;
        try
        {
            invite = await FindInviteByTokenAsync(normalizedToken, cancellationToken);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger?.LogError(exception, "invite claim lookup failed");
            return new InviteClaimResult(
                500,
                "We could not claim this invitation. Please try again."
            );
        }

        if (invite is null)
        {
            logger?.LogWarning("invite claim rejected: reason=invalid-token");
            return new InviteClaimResult(400, InvalidTokenMessage);
        }

        var inviteId = ReadString(invite, IdField);
        if (string.IsNullOrWhiteSpace(inviteId))
            return new InviteClaimResult(400, InvalidTokenMessage);

        var gate = _claimLocks.GetOrAdd(inviteId, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(cancellationToken);
        try
        {
            return await ClaimLockedAsync(
                principal,
                normalizedToken,
                inviteId,
                displayAlias,
                cancellationToken
            );
        }
        finally
        {
            gate.Release();
        }
    }

    private async Task<InviteClaimResult> ClaimLockedAsync(
        AuthenticatedPrincipal principal,
        string token,
        string inviteId,
        string? requestedAlias,
        CancellationToken cancellationToken
    )
    {
        var invite = await documents.GetAsync(InvitesEntity, inviteId, null, cancellationToken);
        if (invite is null || IsDeleted(invite) || !TokenMatches(invite, token))
        {
            logger?.LogWarning("invite claim rejected: reason=invalid-token");
            return new InviteClaimResult(400, InvalidTokenMessage);
        }

        var now = _timeProvider.GetUtcNow();
        var lifecycleFailure = ValidateInviteLifecycle(invite, inviteId, now);
        if (lifecycleFailure is not null)
            return lifecycleFailure;

        if (!TryReadInviteContent(invite, out var householdId, out var role))
        {
            logger?.LogWarning(
                "invite claim rejected: reason=malformed-invite invite={InviteId}",
                inviteId
            );
            return new InviteClaimResult(400, InvalidTokenMessage);
        }

        var selectedAlias = requestedAlias?.Trim();
        if (string.IsNullOrWhiteSpace(selectedAlias))
            return new InviteClaimResult(400, "Missing display alias.");

        var contributors = await LoadContributorsAsync(householdId, cancellationToken);
        var existingContributor = contributors
            .Where(candidate => !IsDeleted(candidate))
            .FirstOrDefault(candidate => MatchesPrincipal(principal, candidate));
        var aliasFailure = ValidateAlias(
            selectedAlias,
            inviteId,
            contributors,
            existingContributor
        );
        if (aliasFailure is not null)
            return aliasFailure;

        var chronicleIds = await LoadChronicleIdsAsync(householdId, cancellationToken);
        var context = new ClaimContext(
            principal,
            inviteId,
            householdId,
            role,
            selectedAlias,
            chronicleIds,
            now
        );
        var outcome = await WriteClaimAsync(
            context,
            invite,
            existingContributor,
            token,
            cancellationToken
        );
        if (outcome.Failure is not null)
            return outcome.Failure;

        if (logger?.IsEnabled(LogLevel.Information) == true)
        {
            logger.LogInformation(
                "invite claimed invite={InviteId} household={HouseholdId} contributor={ContributorId} role={Role}",
                inviteId,
                householdId,
                outcome.ContributorId,
                role.ToDisplayName()
            );
        }
        await PublishEventsAsync(context, outcome.ContributorId, existingContributor);
        return new InviteClaimResult(
            200,
            Document: BuildResponseDocument(outcome.UpdatedInvite, selectedAlias)
        );
    }

    private InviteClaimResult? ValidateInviteLifecycle(
        JObject invite,
        string inviteId,
        DateTimeOffset now
    )
    {
        var status = ReadString(invite, StatusField) ?? PendingStatus;
        if (
            status == ClaimedStatus
            || !string.IsNullOrWhiteSpace(ReadString(invite, ClaimedAtField))
        )
        {
            logger?.LogWarning(
                "invite claim rejected: reason=already-claimed invite={InviteId}",
                inviteId
            );
            return new InviteClaimResult(409, "This invitation has already been claimed.");
        }
        if (status == RevokedStatus)
        {
            logger?.LogWarning("invite claim rejected: reason=revoked invite={InviteId}", inviteId);
            return new InviteClaimResult(410, "This invitation has been revoked.");
        }
        if (status != PendingStatus)
        {
            logger?.LogWarning(
                "invite claim rejected: reason=invalid-status invite={InviteId}",
                inviteId
            );
            return new InviteClaimResult(400, InvalidTokenMessage);
        }

        var expiresRaw = ReadString(invite, ExpiresAtField);
        if (string.IsNullOrWhiteSpace(expiresRaw))
            return null;
        if (!InviteToken.TryResolveExpiry(expiresRaw, now, out var expiresAt, out _))
        {
            logger?.LogWarning(
                "invite claim rejected: reason=invalid-expiry invite={InviteId}",
                inviteId
            );
            return new InviteClaimResult(400, InvalidTokenMessage);
        }
        if (now < expiresAt)
            return null;

        logger?.LogWarning("invite claim rejected: reason=expired invite={InviteId}", inviteId);
        return new InviteClaimResult(410, "This invitation has expired.");
    }

    private static bool TryReadInviteContent(
        JObject invite,
        out string householdId,
        out MemoryWellRole role
    )
    {
        householdId = ReadString(invite, HouseholdIdField) ?? "";
        var parsedRole = MemoryWellRoleExtensions.Parse(ReadString(invite, RoleField));
        role = parsedRole ?? default;
        return !string.IsNullOrWhiteSpace(householdId) && parsedRole is not null;
    }

    private InviteClaimResult? ValidateAlias(
        string selectedAlias,
        string inviteId,
        IReadOnlyList<JObject> contributors,
        JObject? excludedContributor
    )
    {
        var existingAliases = CollectAliases(contributors, excludedContributor);
        var validation = Guardian.ValidateAlias(selectedAlias, existingAliases);
        if (validation.Ok)
            return null;
        if (validation.Reason is "not-unique" or "conflict")
        {
            logger?.LogWarning(
                "invite claim rejected: reason=alias-conflict invite={InviteId}",
                inviteId
            );
            return new InviteClaimResult(
                409,
                "That display alias is already in use in this household."
            );
        }
        return new InviteClaimResult(400, "Display alias is invalid.");
    }

    private Task<IReadOnlyList<JObject>> LoadContributorsAsync(
        string householdId,
        CancellationToken cancellationToken
    ) =>
        documents.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken
        );

    private async Task<string[]> LoadChronicleIdsAsync(
        string householdId,
        CancellationToken cancellationToken
    )
    {
        var chronicles = await documents.ListAsync(
            ChroniclesEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken
        );
        return chronicles
            .Select(chronicle => ReadString(chronicle, IdField))
            .Where(id => !string.IsNullOrWhiteSpace(id))
            .Select(id => id!)
            .Distinct(StringComparer.Ordinal)
            .OrderBy(id => id, StringComparer.Ordinal)
            .ToArray();
    }

    private async Task<ClaimWriteOutcome> WriteClaimAsync(
        ClaimContext context,
        JObject invite,
        JObject? existingContributor,
        string token,
        CancellationToken cancellationToken
    )
    {
        var originalInvite = (JObject)invite.DeepClone();
        var originalContributor = existingContributor is null
            ? null
            : (JObject)existingContributor.DeepClone();
        var updatedContributor = BuildContributor(context, invite, existingContributor);
        var contributorId = ReadString(updatedContributor, IdField)!;
        var updatedInvite = BuildClaimedInvite(context, invite, contributorId, token);
        var histories = BuildAliasHistories(context, contributorId, existingContributor);

        var inviteWritten = false;
        var contributorWritten = false;
        var writtenHistories = new List<JObject>();
        try
        {
            await documents.UpsertAsync(InvitesEntity, updatedInvite, cancellationToken);
            inviteWritten = true;
            await documents.UpsertAsync(ContributorsEntity, updatedContributor, cancellationToken);
            contributorWritten = true;
            foreach (var history in histories)
            {
                await documents.UpsertAsync(AliasHistoryEntity, history, cancellationToken);
                writtenHistories.Add(history);
            }
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            await RollbackAsync(
                originalInvite,
                inviteWritten,
                originalContributor,
                updatedContributor,
                contributorWritten,
                writtenHistories
            );
            throw;
        }
        catch (Exception exception)
        {
            logger?.LogError(
                exception,
                "invite claim write failed invite={InviteId}",
                context.InviteId
            );
            var rolledBack = await RollbackAsync(
                originalInvite,
                inviteWritten,
                originalContributor,
                updatedContributor,
                contributorWritten,
                writtenHistories
            );
            return new ClaimWriteOutcome(
                new InviteClaimResult(
                    500,
                    rolledBack
                        ? "We could not claim this invitation. No changes were kept."
                        : "We could not claim this invitation. Please try again."
                ),
                contributorId,
                updatedInvite
            );
        }

        return new ClaimWriteOutcome(null, contributorId, updatedInvite);
    }

    private async Task<JObject?> FindInviteByTokenAsync(
        string token,
        CancellationToken cancellationToken
    )
    {
        var hash = InviteToken.Hash(token);
        var hashed = await documents.ListAsync(
            InvitesEntity,
            new Dictionary<string, string> { [InviteToken.TokenHashField] = hash },
            cancellationToken
        );
        var match = hashed.FirstOrDefault(invite =>
            !IsDeleted(invite) && TokenMatches(invite, token)
        );
        if (match is not null)
            return match;

        // Legacy/test fixtures may still store a plaintext code. Look them up
        // with constant-time comparison and upgrade the record on claim.
        var all = await documents.ListAsync(InvitesEntity, null, cancellationToken);
        return all.FirstOrDefault(invite => !IsDeleted(invite) && TokenMatches(invite, token));
    }

    private static bool TokenMatches(JObject invite, string token)
    {
        foreach (var field in new[] { InviteToken.TokenHashField, CodeHashField })
        {
            var stored = ReadString(invite, field);
            if (InviteToken.Matches(token, stored))
                return true;
        }
        foreach (var field in new[] { CodeField, TokenField })
        {
            var legacy = ReadString(invite, field);
            if (InviteToken.MatchesLegacyPlaintext(token, legacy))
                return true;
        }
        return false;
    }

    private static JObject BuildContributor(ClaimContext context, JObject invite, JObject? existing)
    {
        var contributor = existing is null
            ? new JObject
            {
                [IdField] = Uuid5
                    .Create($"contributor|{context.HouseholdId}|{context.Principal.UserId}")
                    .ToString(),
                [HouseholdIdField] = context.HouseholdId,
                [CreatedAtField] = context.NowIso,
                [CadenceField] = MonthlyCadence,
                [StatusField] = "active",
            }
            : (JObject)existing.DeepClone();

        contributor["userId"] = context.Principal.UserId;
        contributor["identityProvider"] = context.Principal.IdentityProvider;
        if (string.IsNullOrWhiteSpace(ReadString(contributor, "name")))
            contributor["name"] = string.IsNullOrWhiteSpace(context.Principal.UserDetails)
                ? context.Principal.UserId
                : context.Principal.UserDetails;
        contributor[RoleField] = context.Role.ToDisplayName();
        var relation = ReadString(invite, CanonicalRelationField);
        if (!string.IsNullOrWhiteSpace(relation))
        {
            contributor[CanonicalRelationField] = relation;
            contributor[RelationField] = relation;
        }
        else if (
            contributor[CanonicalRelationField] is null
            && contributor[RelationField] is not null
        )
        {
            contributor[CanonicalRelationField] = contributor[RelationField]!.DeepClone();
        }
        if (contributor[StatusField] is null)
            contributor[StatusField] = "active";

        var aliases = NormalizeAliases(contributor[DisplayAliasField]);
        foreach (var chronicleId in context.ChronicleIds)
            aliases[chronicleId] = context.SelectedAlias;
        aliases[LegacyFallbackKey] = context.SelectedAlias;
        contributor[DisplayAliasField] = JObject.FromObject(aliases);

        if (contributor["promptCadence"] is not JObject cadences)
        {
            cadences = new JObject();
            foreach (var chronicleId in context.ChronicleIds)
                cadences[chronicleId] = contributor[CadenceField]?.Value<string>()
                    ?? MonthlyCadence;
            contributor["promptCadence"] = cadences;
        }
        if (string.IsNullOrWhiteSpace(ReadString(contributor, CadenceField)))
            contributor[CadenceField] = MonthlyCadence;
        contributor[UpdatedAtField] = context.NowIso;
        return contributor;
    }

    private static JObject BuildClaimedInvite(
        ClaimContext context,
        JObject invite,
        string contributorId,
        string token
    )
    {
        var updated = (JObject)invite.DeepClone();
        updated[StatusField] = ClaimedStatus;
        updated[ClaimedAtField] = context.NowIso;
        updated[ClaimedByField] = context.Principal.UserId;
        updated[ContributorIdField] = contributorId;
        updated[DisplayAliasField] = context.SelectedAlias;
        updated[UpdatedAtField] = context.NowIso;
        updated[InviteToken.TokenHashField] = InviteToken.Hash(token);
        updated.Remove(CodeField);
        updated.Remove(TokenField);
        updated.Remove(CodeHashField);
        return updated;
    }

    private static JObject[] BuildAliasHistories(
        ClaimContext context,
        string contributorId,
        JObject? existingContributor
    )
    {
        var existingAliases = NormalizeAliases(existingContributor?[DisplayAliasField]);
        var targets =
            context.ChronicleIds.Length > 0 ? context.ChronicleIds : new[] { LegacyFallbackKey };
        return targets
            .Select(chronicleId =>
            {
                var previous = existingAliases.TryGetValue(chronicleId, out var exact)
                    ? exact
                    : existingAliases.GetValueOrDefault(LegacyFallbackKey);
                return new JObject
                {
                    [IdField] = Uuid5
                        .Create($"alias-history|invite|{context.InviteId}|{chronicleId}")
                        .ToString(),
                    [HouseholdIdField] = context.HouseholdId,
                    [ChronicleIdField] = chronicleId,
                    [ContributorIdField] = contributorId,
                    ["previousAlias"] = previous is null ? JValue.CreateNull() : previous,
                    ["newAlias"] = context.SelectedAlias,
                    ["sourceInviteId"] = context.InviteId,
                    ["sourceFlagId"] = JValue.CreateNull(),
                    ["changedAt"] = context.NowIso,
                    [CreatedAtField] = context.NowIso,
                };
            })
            .ToArray();
    }

    private static JObject BuildResponseDocument(JObject updatedInvite, string selectedAlias)
    {
        var response = (JObject)updatedInvite.DeepClone();
        response.Remove(InviteToken.TokenHashField);
        response.Remove(CodeField);
        response.Remove(TokenField);
        response.Remove(CodeHashField);
        response[DisplayAliasField] = selectedAlias;
        return response;
    }

    private async Task<bool> RollbackAsync(
        JObject originalInvite,
        bool inviteWritten,
        JObject? originalContributor,
        JObject updatedContributor,
        bool contributorWritten,
        IReadOnlyList<JObject> writtenHistories
    )
    {
        var allRestored = true;
        foreach (var history in writtenHistories.Reverse())
        {
            var historyId = ReadString(history, IdField);
            var chronicleId = ReadString(history, ChronicleIdField);
            if (string.IsNullOrWhiteSpace(historyId))
                continue;
            allRestored &= await RetryAsync(
                () =>
                    documents.DeleteAsync(
                        AliasHistoryEntity,
                        historyId,
                        chronicleId,
                        CancellationToken.None
                    ),
                "delete alias history"
            );
        }

        if (contributorWritten)
        {
            if (originalContributor is null)
            {
                var contributorId = ReadString(updatedContributor, IdField);
                var householdId = ReadString(updatedContributor, HouseholdIdField);
                if (!string.IsNullOrWhiteSpace(contributorId))
                {
                    allRestored &= await RetryAsync(
                        () =>
                            documents.DeleteAsync(
                                ContributorsEntity,
                                contributorId,
                                householdId,
                                CancellationToken.None
                            ),
                        "delete new contributor"
                    );
                }
            }
            else
            {
                allRestored &= await RetryAsync(
                    () =>
                        documents.UpsertAsync(
                            ContributorsEntity,
                            (JObject)originalContributor.DeepClone(),
                            CancellationToken.None
                        ),
                    "restore contributor"
                );
            }
        }

        if (inviteWritten)
        {
            allRestored &= await RetryAsync(
                () =>
                    documents.UpsertAsync(
                        InvitesEntity,
                        (JObject)originalInvite.DeepClone(),
                        CancellationToken.None
                    ),
                "restore invite"
            );
        }

        return allRestored;
    }

    private async Task<bool> RetryAsync(Func<Task> action, string step)
    {
        for (var attempt = 0; attempt < RollbackAttempts; attempt++)
        {
            try
            {
                await action();
                return true;
            }
            catch (Exception exception) when (attempt < RollbackAttempts - 1)
            {
                logger?.LogWarning(
                    exception,
                    "invite claim rollback step {Step} failed; retrying",
                    step
                );
                await Task.Delay(TimeSpan.FromMilliseconds(25 * (attempt + 1)));
            }
            catch (Exception exception)
            {
                logger?.LogError(exception, "invite claim rollback step {Step} failed", step);
                return false;
            }
        }
        return false;
    }

    private async Task PublishEventsAsync(
        ClaimContext context,
        string contributorId,
        JObject? existingContributor
    )
    {
        var existingAliases = NormalizeAliases(existingContributor?[DisplayAliasField]);
        var inviteClaimed = new DomainEvent(
            "invite.claimed",
            $"invites/{context.InviteId}",
            new Dictionary<string, object?>
            {
                ["invite_id"] = context.InviteId,
                ["household_id"] = context.HouseholdId,
                ["contributor_id"] = contributorId,
                ["role"] = context.Role.ToDisplayName(),
                ["claimed_by"] = context.Principal.UserId,
                ["claimed_at"] = context.NowIso,
            },
            Id: Uuid5.Create($"invite.claimed|{context.InviteId}").ToString(),
            Time: context.Now
        );

        var targets =
            context.ChronicleIds.Length > 0 ? context.ChronicleIds : new[] { LegacyFallbackKey };
        try
        {
            await events.PublishAsync(inviteClaimed, CancellationToken.None);
            foreach (var chronicleId in targets)
            {
                var previous = existingAliases.TryGetValue(chronicleId, out var exact)
                    ? exact
                    : existingAliases.GetValueOrDefault(LegacyFallbackKey);
                var data = new Dictionary<string, object?>
                {
                    ["contributor_id"] = contributorId,
                    ["display_alias"] = context.SelectedAlias,
                    ["household_id"] = context.HouseholdId,
                    ["invite_id"] = context.InviteId,
                };
                if (previous is not null)
                    data["previous_alias"] = previous;
                string subject;
                if (chronicleId == LegacyFallbackKey)
                {
                    subject = $"contributors/{contributorId}/aliases";
                }
                else
                {
                    data[ChronicleIdField] = chronicleId;
                    subject = $"contributors/{contributorId}/aliases/{chronicleId}";
                }
                await events.PublishAsync(
                    new DomainEvent(
                        "alias.updated",
                        subject,
                        data,
                        Id: Uuid5
                            .Create($"alias.updated|invite|{context.InviteId}|{chronicleId}")
                            .ToString(),
                        Time: context.Now
                    ),
                    CancellationToken.None
                );
            }
        }
        catch (Exception exception)
        {
            logger?.LogError(
                exception,
                "invite claim event publication failed invite={InviteId}",
                context.InviteId
            );
        }
    }

    private static HashSet<string> CollectAliases(
        IEnumerable<JObject> contributors,
        JObject? excluded
    )
    {
        var excludedId = excluded is null ? null : ReadString(excluded, IdField);
        return contributors
            .Where(contributor =>
                excluded is null
                || !string.Equals(
                    ReadString(contributor, IdField),
                    excludedId,
                    StringComparison.Ordinal
                )
            )
            .SelectMany(contributor => NormalizeAliases(contributor[DisplayAliasField]).Values)
            .Where(alias => !string.IsNullOrWhiteSpace(alias))
            .ToHashSet(StringComparer.Ordinal);
    }

    private static Dictionary<string, string> NormalizeAliases(JToken? token)
    {
        var aliases = new Dictionary<string, string>(StringComparer.Ordinal);
        if (token is JValue value && value.Type == JTokenType.String)
        {
            var alias = value.Value<string>()?.Trim();
            if (!string.IsNullOrWhiteSpace(alias))
                aliases[LegacyFallbackKey] = alias;
            return aliases;
        }
        if (token is not JObject map)
            return aliases;
        foreach (var property in map.Properties())
        {
            if (property.Value.Type != JTokenType.String)
                continue;
            var alias = property.Value.Value<string>()?.Trim();
            if (!string.IsNullOrWhiteSpace(alias))
                aliases[property.Name] = alias;
        }
        return aliases;
    }

    private static bool MatchesPrincipal(AuthenticatedPrincipal principal, JObject contributor)
    {
        var userId = contributor["userId"]?.Value<string>();
        if (
            string.IsNullOrWhiteSpace(userId)
            || !userId.Equals(principal.UserId, StringComparison.Ordinal)
        )
        {
            return false;
        }
        var provider = contributor["identityProvider"]?.Value<string>();
        return string.IsNullOrWhiteSpace(provider)
            || provider.Equals(principal.IdentityProvider, StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsDeleted(JObject document) =>
        document["isDeleted"]?.Type == JTokenType.Boolean && document["isDeleted"]!.Value<bool>()
        || !string.IsNullOrWhiteSpace(ReadString(document, "deletedAt"));

    private static string? ReadString(JObject? document, string property) =>
        document?[property]?.Type == JTokenType.String ? document[property]!.Value<string>() : null;
}
