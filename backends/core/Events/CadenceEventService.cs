using System.Globalization;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Events;

/// <summary>
/// Sweeps contributor cadence settings and emits checkin.due events for
/// contributors whose cadence is due. Timer and Event Grid handlers share this
/// logic so cadence rules live in one place.
/// </summary>
public sealed class CadenceEventService(IDocumentStore documents, IEventPublisher events)
{
    public async Task<IReadOnlyList<DomainEvent>> EmitDueAsync(
        DateTimeOffset? now = null,
        CancellationToken cancellationToken = default
    )
    {
        var timestamp = now ?? DateTimeOffset.UtcNow;
        var contributors = await documents.ListAsync("contributors", null, cancellationToken);
        var prompts = await documents.ListAsync("prompts", null, cancellationToken);
        var lastPrompts = prompts
            .Select(prompt => new
            {
                ChronicleId = prompt["chronicleId"]?.Value<string>(),
                ContributorId = prompt["contributorId"]?.Value<string>(),
                CreatedAt = ParseDate(prompt["createdAt"]?.Value<string>()),
            })
            .Where(item => item.ChronicleId is not null && item.ContributorId is not null)
            .GroupBy(item => $"{item.ChronicleId}|{item.ContributorId}", StringComparer.Ordinal)
            .ToDictionary(
                group => group.Key,
                group =>
                    group
                        .Where(item => item.CreatedAt is not null)
                        .Select(item => item.CreatedAt)
                        .Max(),
                StringComparer.Ordinal
            );

        var emitted = new List<DomainEvent>();
        foreach (var contributor in contributors)
        {
            var contributorId = contributor["id"]?.Value<string>();
            if (string.IsNullOrWhiteSpace(contributorId))
                continue;
            if (contributor["promptCadence"] is not JObject cadences)
                continue;

            var householdId = contributor["householdId"]?.Value<string>();
            foreach (var cadenceProperty in cadences.Properties())
            {
                var chronicleId = cadenceProperty.Name;
                var cadence = cadenceProperty.Value?.Value<string>() ?? "none";
                lastPrompts.TryGetValue($"{chronicleId}|{contributorId}", out var lastAt);
                if (!Prompter.IsDue(cadence, lastAt, timestamp))
                    continue;

                var alias = ReadAlias(contributor, chronicleId);
                var eventId = $"checkin-due-{chronicleId}-{contributorId}-{timestamp:yyyyMMdd}";
                var domainEvent = new DomainEvent(
                    "checkin.due",
                    $"chronicles/{chronicleId}/contributors/{contributorId}",
                    new Dictionary<string, object?>
                    {
                        ["chronicle_id"] = chronicleId,
                        ["contributor_id"] = contributorId,
                        ["household_id"] = householdId,
                        ["alias"] = alias,
                        ["cadence"] = cadence,
                    },
                    Id: eventId,
                    Time: timestamp
                );
                await events.PublishAsync(domainEvent, cancellationToken);
                emitted.Add(domainEvent);
            }
        }

        return emitted;
    }

    private static DateTimeOffset? ParseDate(string? value) =>
        DateTimeOffset.TryParse(
            value,
            CultureInfo.InvariantCulture,
            DateTimeStyles.RoundtripKind,
            out var parsed
        )
            ? parsed
            : null;

    private static string ReadAlias(JObject contributor, string chronicleId)
    {
        var alias = contributor["displayAlias"];
        if (alias is JObject map)
        {
            return map[chronicleId]?.Value<string>()
                ?? map["*"]?.Value<string>()
                ?? map.Properties()
                    .Select(property => property.Value?.Value<string>())
                    .FirstOrDefault()
                ?? "Contributor";
        }

        return alias?.Type == JTokenType.String
            ? alias.Value<string>() ?? "Contributor"
            : "Contributor";
    }
}
