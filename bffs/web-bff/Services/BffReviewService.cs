using System.Collections.Concurrent;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Services;

/// <summary>
/// Applies owner-approved alias changes as one server-side operation. Writes
/// are serialized per household/contributor/chronicle and compensated in
/// reverse order when a later write fails.
/// </summary>
public sealed class BffReviewService(
    IBffCosmosStore store,
    BffAuthorizationService authorization,
    ILogger<BffReviewService>? logger = null)
{
    private const int RollbackAttempts = 3;
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _applyLocks = new(StringComparer.Ordinal);

    public async Task<BffResult> ApplyAliasAsync(
        AuthenticatedPrincipal? principal,
        string flagId,
        CancellationToken cancellationToken)
    {
        if (!store.IsConfigured)
            return BffResult.Text(503, "Cosmos not configured");
        if (principal is null)
            return BffResult.Text(401, "Unauthorized");
        if (string.IsNullOrWhiteSpace(flagId))
            return BffResult.Text(400, "Missing flag id");

        var flag = await store.FindAsync("flags", flagId, null, cancellationToken);
        if (flag is null)
            return BffResult.Text(404, "Not found");

        var householdId = await ResolveHouseholdIdAsync(flag, cancellationToken);
        var decision = await authorization.AuthorizeAsync(
            principal,
            "flags",
            "POST",
            householdId,
            flag,
            cancellationToken);
        if (!decision.Allowed)
            return BffResult.Text(decision.StatusCode, decision.Message);

        if (ReadAliasStatus(flag) == "approved")
            return BffResult.Json(200, flag.ToString());

        var validation = ValidatePendingAliasFlag(flag, householdId);
        if (validation is not null)
            return validation;

        var contributorId = ReadString(flag, "contributorId");
        var chronicleId = ReadString(flag, "chronicleId");
        var targetHouseholdId = ReadString(flag, "householdId") ?? householdId!;
        var lockKey = $"{targetHouseholdId}\u001f{contributorId}\u001f{chronicleId}";
        var gate = _applyLocks.GetOrAdd(lockKey, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(cancellationToken);
        try
        {
            return await ApplyAliasLockedAsync(
                flagId,
                targetHouseholdId,
                contributorId!,
                chronicleId!,
                cancellationToken);
        }
        finally
        {
            gate.Release();
        }
    }

    private async Task<BffResult> ApplyAliasLockedAsync(
        string flagId,
        string householdId,
        string contributorId,
        string chronicleId,
        CancellationToken cancellationToken)
    {
        var flag = await store.FindAsync("flags", flagId, null, cancellationToken);
        if (flag is null)
            return BffResult.Text(404, "Not found");
        if (ReadAliasStatus(flag) == "approved")
            return BffResult.Json(200, flag.ToString());
        if (ReadAliasStatus(flag) != "pending")
            return BffResult.Text(409, "Alias request is no longer pending");

        var requestedAlias = ReadString(flag, "requestedAlias")?.Trim();
        if (string.IsNullOrWhiteSpace(requestedAlias))
            return BffResult.Text(400, "Alias request is missing requestedAlias");
        if (!string.Equals(ReadString(flag, "contributorId"), contributorId, StringComparison.Ordinal)
            || !string.Equals(ReadString(flag, "chronicleId"), chronicleId, StringComparison.Ordinal))
        {
            return BffResult.Text(409, "Alias request changed while applying");
        }

        var contributors = await store.ListAsync(
            "contributors",
            new Dictionary<string, string> { ["householdId"] = householdId },
            cancellationToken);
        var contributor = contributors.FirstOrDefault(candidate =>
            string.Equals(ReadString(candidate, "id"), contributorId, StringComparison.Ordinal));
        if (contributor is null)
            return BffResult.Text(404, "Contributor not found");

        var originalContributor = (JObject)contributor.DeepClone();
        var aliases = NormalizeDisplayAlias(contributor["displayAlias"]);
        var previousAlias = aliases.TryGetValue(chronicleId, out var chronicleAlias)
            ? chronicleAlias
            : aliases.GetValueOrDefault("*");
        aliases[chronicleId] = requestedAlias;

        var updatedContributor = (JObject)contributor.DeepClone();
        updatedContributor["displayAlias"] = JObject.FromObject(aliases);

        var now = DateTimeOffset.UtcNow.ToString("O");
        var historyId = Uuid5.Create($"alias-history|{flagId}").ToString();
        var history = new JObject
        {
            ["id"] = historyId,
            ["createdAt"] = now,
            ["householdId"] = householdId,
            ["chronicleId"] = chronicleId,
            ["contributorId"] = contributorId,
            ["previousAlias"] = previousAlias,
            ["newAlias"] = requestedAlias,
            ["sourceFlagId"] = flagId,
            ["changedAt"] = now,
        };
        var updatedFlag = (JObject)flag.DeepClone();
        updatedFlag["status"] = "approved";

        var contributorWritten = false;
        var historyWritten = false;
        try
        {
            await store.UpsertAsync("contributors", updatedContributor, cancellationToken);
            contributorWritten = true;
            await store.UpsertAsync("aliasHistory", history, cancellationToken);
            historyWritten = true;
            await store.UpsertAsync("flags", updatedFlag, cancellationToken);
            return BffResult.Json(200, updatedFlag.ToString());
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            await RollbackAsync(
                flagId,
                contributorWritten,
                originalContributor,
                historyWritten,
                historyId,
                chronicleId);
            throw;
        }
        catch (Exception exception)
        {
            logger?.LogError(exception, "Alias apply failed for flag {FlagId}", flagId);
            var rolledBack = await RollbackAsync(
                flagId,
                contributorWritten,
                originalContributor,
                historyWritten,
                historyId,
                chronicleId);
            return BffResult.Text(
                500,
                rolledBack
                    ? "Alias apply failed; no changes were kept."
                    : "Alias apply failed; rollback incomplete.");
        }
    }

    private async Task<bool> RollbackAsync(
        string flagId,
        bool contributorWritten,
        JObject originalContributor,
        bool historyWritten,
        string historyId,
        string chronicleId)
    {
        var succeeded = true;
        if (historyWritten)
        {
            var historyRemoved = await RetryAsync(
                () => store.DeleteAsync("aliasHistory", historyId, chronicleId, CancellationToken.None),
                "delete alias history",
                flagId);
            succeeded = succeeded && historyRemoved;
        }

        if (contributorWritten)
        {
            var contributorRestored = await RetryAsync(
                () => store.UpsertAsync(
                    "contributors",
                    (JObject)originalContributor.DeepClone(),
                    CancellationToken.None),
                "restore contributor",
                flagId);
            succeeded = succeeded && contributorRestored;
        }

        return succeeded;
    }

    private async Task<bool> RetryAsync(Func<Task> action, string step, string flagId)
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
                    "Alias rollback step {Step} failed for flag {FlagId}; retrying",
                    step,
                    flagId);
                await Task.Delay(TimeSpan.FromMilliseconds(25 * (attempt + 1)));
            }
            catch (Exception exception)
            {
                logger?.LogError(
                    exception,
                    "Alias rollback step {Step} failed for flag {FlagId}",
                    step,
                    flagId);
                return false;
            }
        }

        return false;
    }

    private static BffResult? ValidatePendingAliasFlag(JObject flag, string? resolvedHouseholdId)
    {
        if (!string.Equals(ReadString(flag, "type"), "alias", StringComparison.Ordinal))
            return BffResult.Text(400, "Not an alias flag");
        var status = ReadAliasStatus(flag);
        if (status != "pending")
            return BffResult.Text(409, "Alias request is no longer pending");
        if (string.IsNullOrWhiteSpace(ReadString(flag, "contributorId")))
            return BffResult.Text(400, "Alias request is missing contributorId");
        if (string.IsNullOrWhiteSpace(ReadString(flag, "chronicleId")))
            return BffResult.Text(400, "Alias request is missing chronicleId");
        if (string.IsNullOrWhiteSpace(ReadString(flag, "requestedAlias")))
            return BffResult.Text(400, "Alias request is missing requestedAlias");
        if (string.IsNullOrWhiteSpace(ReadString(flag, "householdId"))
            && string.IsNullOrWhiteSpace(resolvedHouseholdId))
        {
            return BffResult.Text(400, "Alias request is missing householdId");
        }

        return null;
    }

    private async Task<string?> ResolveHouseholdIdAsync(
        JObject flag,
        CancellationToken cancellationToken)
    {
        var householdId = ReadString(flag, "householdId");
        if (!string.IsNullOrWhiteSpace(householdId))
            return householdId;
        var chronicleId = ReadString(flag, "chronicleId");
        if (string.IsNullOrWhiteSpace(chronicleId))
            return null;
        var chronicle = await store.FindAsync("chronicles", chronicleId, null, cancellationToken);
        return ReadString(chronicle, "householdId");
    }

    private static Dictionary<string, string> NormalizeDisplayAlias(JToken? token)
    {
        var aliases = new Dictionary<string, string>(StringComparer.Ordinal);
        if (token is JValue value && value.Type == JTokenType.String)
        {
            var alias = value.Value<string>()?.Trim();
            if (!string.IsNullOrWhiteSpace(alias))
                aliases["*"] = alias;
            return aliases;
        }

        if (token is not JObject aliasMap)
            return aliases;
        foreach (var property in aliasMap.Properties())
        {
            if (property.Value.Type != JTokenType.String)
                continue;
            var alias = property.Value.Value<string>()?.Trim();
            if (!string.IsNullOrWhiteSpace(alias))
                aliases[property.Name] = alias;
        }

        return aliases;
    }

    private static string ReadAliasStatus(JObject flag) => ReadString(flag, "status") ?? "pending";

    private static string? ReadString(JObject? document, string property) =>
        document?[property]?.Type == JTokenType.String
            ? document[property]!.Value<string>()
            : null;
}
