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
    int? RetryAfterSeconds = null)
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
    TimeProvider? timeProvider = null)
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
    private const string LegacyFallbackKey = "*";
    private const int RollbackAttempts = 3;

    private readonly InviteClaimRateLimiter _rateLimiter = rateLimiter ?? new InviteClaimRateLimiter();
    private readonly TimeProvider _timeProvider = timeProvider ?? TimeProvider.System;
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _claimLocks = new(StringComparer.Ordinal);

    public async Task<InviteClaimResult> ClaimAsync(
        AuthenticatedPrincipal? principal,
        string? token,
        string? displayAlias,
        CancellationToken cancellationToken = default)
    {
        if (!documents.IsConfigured)
            return new InviteClaimResult(503, "Invite service is not configured.");
        if (principal is null)
            return new InviteClaimResult(401, "Unauthorized.");
        if (string.IsNullOrWhiteSpace(principal.UserId))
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
                RetryAfterSeconds: Math.Max(1, (int)Math.Ceiling(retryAfter.TotalSeconds)));
        }

        JObject? invite;
        try
        {
            invite = await FindInviteByTokenAsync(normalizedToken, cancellationToken);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger?.LogError(exception, "invite claim lookup failed");
            return new InviteClaimResult(500, "We could not claim this invitation. Please try again.");
        }

        if (invite is null)
        {
            logger?.LogWarning("invite claim rejected: reason=invalid-token");
            return new InviteClaimResult(400, "Invalid invite token.");
        }

        var inviteId = ReadString(invite, "id");
        if (string.IsNullOrWhiteSpace(inviteId))
            return new InviteClaimResult(400, "Invalid invite token.");

        var gate = _claimLocks.GetOrAdd(inviteId, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(cancellationToken);
        try
        {
            return await ClaimLockedAsync(
                principal,
                normalizedToken,
                inviteId,
                displayAlias,
                cancellationToken);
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
        CancellationToken cancellationToken)
    {
        var invite = await documents.GetAsync(InvitesEntity, inviteId, null, cancellationToken);
        if (invite is null || IsDeleted(invite) || !TokenMatches(invite, token))
        {
            logger?.LogWarning("invite claim rejected: reason=invalid-token");
            return new InviteClaimResult(400, "Invalid invite token.");
        }

        var status = ReadString(invite, StatusField) ?? PendingStatus;
        if (status == ClaimedStatus || !string.IsNullOrWhiteSpace(ReadString(invite, "claimedAt")))
        {
            logger?.LogWarning("invite claim rejected: reason=already-claimed invite={InviteId}", inviteId);
            return new InviteClaimResult(409, "This invitation has already been claimed.");
        }
        if (status == RevokedStatus)
        {
            logger?.LogWarning("invite claim rejected: reason=revoked invite={InviteId}", inviteId);
            return new InviteClaimResult(410, "This invitation has been revoked.");
        }
        if (status != PendingStatus)
        {
            logger?.LogWarning("invite claim rejected: reason=invalid-status invite={InviteId}", inviteId);
            return new InviteClaimResult(400, "Invalid invite token.");
        }

        var now = _timeProvider.GetUtcNow();
        var expiresRaw = ReadString(invite, "expiresAt");
        if (!string.IsNullOrWhiteSpace(expiresRaw))
        {
            if (!InviteToken.TryResolveExpiry(expiresRaw, now, out var expiresAt, out _))
            {
                logger?.LogWarning("invite claim rejected: reason=invalid-expiry invite={InviteId}", inviteId);
                return new InviteClaimResult(400, "Invalid invite token.");
            }
            if (now >= expiresAt)
            {
                logger?.LogWarning("invite claim rejected: reason=expired invite={InviteId}", inviteId);
                return new InviteClaimResult(410, "This invitation has expired.");
            }
        }

        var householdId = ReadString(invite, HouseholdIdField);
        var role = MemoryWellRoleExtensions.Parse(ReadString(invite, "role"));
        if (string.IsNullOrWhiteSpace(householdId) || role is null)
        {
            logger?.LogWarning("invite claim rejected: reason=malformed-invite invite={InviteId}", inviteId);
            return new InviteClaimResult(400, "Invalid invite token.");
        }

        var selectedAlias = requestedAlias?.Trim();
        if (string.IsNullOrWhiteSpace(selectedAlias))
            return new InviteClaimResult(400, "Missing display alias.");

        var contributors = await documents.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken);
        var existingContributor = contributors
            .Where(candidate => !IsDeleted(candidate))
            .FirstOrDefault(candidate => MatchesPrincipal(principal, candidate));
        var existingAliases = CollectAliases(contributors, existingContributor);
        var validation = Guardian.ValidateAlias(selectedAlias, existingAliases);
        if (!validation.Ok)
        {
            if (validation.Reason is "not-unique" or "conflict")
            {
                logger?.LogWarning("invite claim rejected: reason=alias-conflict invite={InviteId}", inviteId);
                return new InviteClaimResult(409, "That display alias is already in use in this household.");
            }
            return new InviteClaimResult(400, "Display alias is invalid.");
        }

        var chronicles = await documents.ListAsync(
            ChroniclesEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken);
        var chronicleIds = chronicles
            .Select(chronicle => ReadString(chronicle, "id"))
            .Where(id => !string.IsNullOrWhiteSpace(id))
            .Select(id => id!)
            .Distinct(StringComparer.Ordinal)
            .OrderBy(id => id, StringComparer.Ordinal)
            .ToArray();

        var originalInvite = (JObject)invite.DeepClone();
        var originalContributor = existingContributor is null
            ? null
            : (JObject)existingContributor.DeepClone();
        var updatedContributor = BuildContributor(
            principal,
            householdId,
            role.Value,
            invite,
            existingContributor,
            selectedAlias,
            chronicleIds,
            now);
        var contributorId = ReadString(updatedContributor, "id")!;
        var updatedInvite = BuildClaimedInvite(
            invite,
            token,
            selectedAlias,
            principal.UserId,
            contributorId,
            now);
        var histories = BuildAliasHistories(
            inviteId,
            householdId,
            contributorId,
            selectedAlias,
            chronicleIds,
            existingContributor,
            now);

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
                writtenHistories);
            throw;
        }
        catch (Exception exception)
        {
            logger?.LogError(exception, "invite claim write failed invite={InviteId}", inviteId);
            var rolledBack = await RollbackAsync(
                originalInvite,
                inviteWritten,
                originalContributor,
                updatedContributor,
                contributorWritten,
                writtenHistories);
            return new InviteClaimResult(
                500,
                rolledBack
                    ? "We could not claim this invitation. No changes were kept."
                    : "We could not claim this invitation. Please try again.");
        }

        var response = BuildResponseDocument(updatedInvite, selectedAlias);
        logger?.LogInformation(
            "invite claimed invite={InviteId} household={HouseholdId} contributor={ContributorId} role={Role}",
            inviteId,
            householdId,
            contributorId,
            role.Value.ToDisplayName());

        await PublishEventsAsync(
            principal,
            inviteId,
            householdId,
            contributorId,
            role.Value,
            selectedAlias,
            chronicleIds,
            existingContributor,
            now);
        return new InviteClaimResult(200, Document: response);
    }

    private async Task<JObject?> FindInviteByTokenAsync(
        string token,
        CancellationToken cancellationToken)
    {
        var hash = InviteToken.Hash(token);
        var hashed = await documents.ListAsync(
            InvitesEntity,
            new Dictionary<string, string> { [InviteToken.TokenHashField] = hash },
            cancellationToken);
        var match = hashed.FirstOrDefault(invite => !IsDeleted(invite) && TokenMatches(invite, token));
        if (match is not null)
            return match;

        // Legacy/test fixtures may still store a plaintext code. Look them up
        // with constant-time comparison and upgrade the record on claim.
        var all = await documents.ListAsync(InvitesEntity, null, cancellationToken);
        return all.FirstOrDefault(invite => !IsDeleted(invite) && TokenMatches(invite, token));
    }

    private static bool TokenMatches(JObject invite, string token)
    {
        foreach (var field in new[] { InviteToken.TokenHashField, "codeHash" })
        {
            var stored = ReadString(invite, field);
            if (InviteToken.Matches(token, stored))
                return true;
        }
        foreach (var field in new[] { "code", "token" })
        {
            var legacy = ReadString(invite, field);
            if (InviteToken.MatchesLegacyPlaintext(token, legacy))
                return true;
        }
        return false;
    }

    private static JObject BuildContributor(
        AuthenticatedPrincipal principal,
        string householdId,
        MemoryWellRole role,
        JObject invite,
        JObject? existing,
        string selectedAlias,
        IReadOnlyList<string> chronicleIds,
        DateTimeOffset now)
    {
        var nowIso = now.ToString("O");
        var contributor = existing is null
            ? new JObject
            {
                ["id"] = Uuid5.Create($"contributor|{householdId}|{principal.UserId}").ToString(),
                [HouseholdIdField] = householdId,
                ["createdAt"] = nowIso,
                ["cadence"] = "monthly",
                ["status"] = "active",
            }
            : (JObject)existing.DeepClone();

        contributor["userId"] = principal.UserId;
        if (string.IsNullOrWhiteSpace(ReadString(contributor, "name")))
            contributor["name"] = string.IsNullOrWhiteSpace(principal.UserDetails)
                ? principal.UserId
                : principal.UserDetails;
        contributor["role"] = role.ToDisplayName();
        var relation = ReadString(invite, "canonicalRelation");
        if (!string.IsNullOrWhiteSpace(relation))
        {
            contributor["canonicalRelation"] = relation;
            contributor["relation"] = relation;
        }
        else if (contributor["canonicalRelation"] is null && contributor["relation"] is not null)
        {
            contributor["canonicalRelation"] = contributor["relation"]!.DeepClone();
        }
        if (contributor["status"] is null)
            contributor["status"] = "active";

        var aliases = NormalizeAliases(contributor["displayAlias"]);
        foreach (var chronicleId in chronicleIds)
            aliases[chronicleId] = selectedAlias;
        aliases[LegacyFallbackKey] = selectedAlias;
        contributor["displayAlias"] = JObject.FromObject(aliases);

        if (contributor["promptCadence"] is not JObject cadences)
        {
            cadences = new JObject();
            foreach (var chronicleId in chronicleIds)
                cadences[chronicleId] = contributor["cadence"]?.Value<string>() ?? "monthly";
            contributor["promptCadence"] = cadences;
        }
        if (string.IsNullOrWhiteSpace(ReadString(contributor, "cadence")))
            contributor["cadence"] = "monthly";
        contributor["updatedAt"] = nowIso;
        return contributor;
    }

    private static JObject BuildClaimedInvite(
        JObject invite,
        string token,
        string selectedAlias,
        string claimedBy,
        string contributorId,
        DateTimeOffset now)
    {
        var updated = (JObject)invite.DeepClone();
        updated[StatusField] = ClaimedStatus;
        updated["claimedAt"] = now.ToString("O");
        updated["claimedBy"] = claimedBy;
        updated[ContributorIdField] = contributorId;
        updated["displayAlias"] = selectedAlias;
        updated["updatedAt"] = now.ToString("O");
        updated[InviteToken.TokenHashField] = InviteToken.Hash(token);
        updated.Remove("code");
        updated.Remove("token");
        updated.Remove("codeHash");
        return updated;
    }

    private static IReadOnlyList<JObject> BuildAliasHistories(
        string inviteId,
        string householdId,
        string contributorId,
        string selectedAlias,
        IReadOnlyList<string> chronicleIds,
        JObject? existingContributor,
        DateTimeOffset now)
    {
        var existingAliases = NormalizeAliases(existingContributor?["displayAlias"]);
        var targets = chronicleIds.Count > 0 ? chronicleIds : [LegacyFallbackKey];
        var nowIso = now.ToString("O");
        return targets
            .Select(chronicleId =>
            {
                var previous = existingAliases.TryGetValue(chronicleId, out var exact)
                    ? exact
                    : existingAliases.GetValueOrDefault(LegacyFallbackKey);
                return new JObject
                {
                    ["id"] = Uuid5.Create($"alias-history|invite|{inviteId}|{chronicleId}").ToString(),
                    [HouseholdIdField] = householdId,
                    [ChronicleIdField] = chronicleId,
                    [ContributorIdField] = contributorId,
                    ["previousAlias"] = previous is null ? JValue.CreateNull() : previous,
                    ["newAlias"] = selectedAlias,
                    ["sourceInviteId"] = inviteId,
                    ["sourceFlagId"] = JValue.CreateNull(),
                    ["changedAt"] = nowIso,
                    ["createdAt"] = nowIso,
                };
            })
            .ToArray();
    }

    private static JObject BuildResponseDocument(JObject updatedInvite, string selectedAlias)
    {
        var response = (JObject)updatedInvite.DeepClone();
        response.Remove(InviteToken.TokenHashField);
        response.Remove("code");
        response.Remove("token");
        response.Remove("codeHash");
        response["displayAlias"] = selectedAlias;
        return response;
    }

    private async Task<bool> RollbackAsync(
        JObject originalInvite,
        bool inviteWritten,
        JObject? originalContributor,
        JObject updatedContributor,
        bool contributorWritten,
        IReadOnlyList<JObject> writtenHistories)
    {
        var allRestored = true;
        foreach (var history in writtenHistories.Reverse())
        {
            var historyId = ReadString(history, "id");
            var chronicleId = ReadString(history, ChronicleIdField);
            if (string.IsNullOrWhiteSpace(historyId))
                continue;
            allRestored &= await RetryAsync(
                () => documents.DeleteAsync(
                    AliasHistoryEntity,
                    historyId,
                    chronicleId,
                    CancellationToken.None),
                "delete alias history");
        }

        if (contributorWritten)
        {
            if (originalContributor is null)
            {
                var contributorId = ReadString(updatedContributor, "id");
                var householdId = ReadString(updatedContributor, HouseholdIdField);
                if (!string.IsNullOrWhiteSpace(contributorId))
                {
                    allRestored &= await RetryAsync(
                        () => documents.DeleteAsync(
                            ContributorsEntity,
                            contributorId,
                            householdId,
                            CancellationToken.None),
                        "delete new contributor");
                }
            }
            else
            {
                allRestored &= await RetryAsync(
                    () => documents.UpsertAsync(
                        ContributorsEntity,
                        (JObject)originalContributor.DeepClone(),
                        CancellationToken.None),
                    "restore contributor");
            }
        }

        if (inviteWritten)
        {
            allRestored &= await RetryAsync(
                () => documents.UpsertAsync(
                    InvitesEntity,
                    (JObject)originalInvite.DeepClone(),
                    CancellationToken.None),
                "restore invite");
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
                    step);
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
        AuthenticatedPrincipal principal,
        string inviteId,
        string householdId,
        string contributorId,
        MemoryWellRole role,
        string selectedAlias,
        IReadOnlyList<string> chronicleIds,
        JObject? existingContributor,
        DateTimeOffset now)
    {
        var existingAliases = NormalizeAliases(existingContributor?["displayAlias"]);
        var nowIso = now.ToString("O");
        var inviteClaimed = new DomainEvent(
            "invite.claimed",
            $"invites/{inviteId}",
            new Dictionary<string, object?>
            {
                ["invite_id"] = inviteId,
                ["household_id"] = householdId,
                ["contributor_id"] = contributorId,
                ["role"] = role.ToDisplayName(),
                ["claimed_by"] = principal.UserId,
                ["claimed_at"] = nowIso,
            },
            Id: Uuid5.Create($"invite.claimed|{inviteId}").ToString(),
            Time: now);

        var targets = chronicleIds.Count > 0 ? chronicleIds : [LegacyFallbackKey];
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
                    ["display_alias"] = selectedAlias,
                    ["household_id"] = householdId,
                    ["invite_id"] = inviteId,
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
                        Id: Uuid5.Create($"alias.updated|invite|{inviteId}|{chronicleId}").ToString(),
                        Time: now),
                    CancellationToken.None);
            }
        }
        catch (Exception exception)
        {
            logger?.LogError(exception, "invite claim event publication failed invite={InviteId}", inviteId);
        }
    }

    private static HashSet<string> CollectAliases(
        IEnumerable<JObject> contributors,
        JObject? excluded)
    {
        var excludedId = excluded is null ? null : ReadString(excluded, "id");
        var aliases = new HashSet<string>(StringComparer.Ordinal);
        foreach (var contributor in contributors)
        {
            if (excluded is not null
                && string.Equals(ReadString(contributor, "id"), excludedId, StringComparison.Ordinal))
            {
                continue;
            }
            foreach (var alias in NormalizeAliases(contributor["displayAlias"]).Values)
            {
                if (!string.IsNullOrWhiteSpace(alias))
                    aliases.Add(alias);
            }
        }
        return aliases;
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
        var values = new[]
        {
            contributor["userId"]?.Value<string>(),
            contributor["contact"]?.Value<string>(),
            contributor["email"]?.Value<string>(),
            contributor["id"]?.Value<string>(),
        };
        return values.Any(value =>
            !string.IsNullOrWhiteSpace(value)
            && (value.Equals(principal.UserId, StringComparison.OrdinalIgnoreCase)
                || value.Equals(principal.UserDetails, StringComparison.OrdinalIgnoreCase)));
    }

    private static bool IsDeleted(JObject document) =>
        document["isDeleted"]?.Type == JTokenType.Boolean && document["isDeleted"]!.Value<bool>()
        || !string.IsNullOrWhiteSpace(ReadString(document, "deletedAt"));

    private static string? ReadString(JObject? document, string property) =>
        document?[property]?.Type == JTokenType.String
            ? document[property]!.Value<string>()
            : null;
}
