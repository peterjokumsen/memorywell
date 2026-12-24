using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class CadenceEventServiceTests
{
    [Fact]
    public async Task EmitsCheckinDueOnlyForDueContributorsAndSuppressesDisallowedCadences()
    {
        var documents = new InMemoryDocumentStore();
        var events = new RecordingEventPublisher();
        var now = new DateTimeOffset(2026, 12, 21, 8, 0, 0, TimeSpan.Zero);
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-weekly",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Nana" },
                ["promptCadence"] = new JObject { ["c1"] = "weekly", ["c2"] = "none" },
            }
        );
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-recent",
                ["householdId"] = "h1",
                ["displayAlias"] = new JObject { ["c1"] = "Grandpa" },
                ["promptCadence"] = new JObject { ["c1"] = "weekly" },
            }
        );
        await documents.UpsertAsync(
            "prompts",
            new JObject
            {
                ["id"] = "prompt-recent",
                ["chronicleId"] = "c1",
                ["contributorId"] = "contrib-recent",
                ["createdAt"] = now.AddDays(-2).ToString("O"),
            }
        );

        var service = new CadenceEventService(documents, events);
        var emitted = await service.EmitDueAsync(now);

        Assert.Single(emitted);
        Assert.Single(events.Events);
        var domainEvent = events.Events[0];
        Assert.Equal("checkin.due", domainEvent.EventType);
        Assert.Equal("chronicles/c1/contributors/contrib-weekly", domainEvent.Subject);
        Assert.Equal("c1", domainEvent.Data["chronicle_id"]);
        Assert.Equal("contrib-weekly", domainEvent.Data["contributor_id"]);
        Assert.Equal("Nana", domainEvent.Data["alias"]);
        Assert.Equal("weekly", domainEvent.Data["cadence"]);
        Assert.Equal("checkin-due-c1-contrib-weekly-20261221", domainEvent.Id);
    }

    [Fact]
    public async Task EmitsNothingWhenNoContributorsAreDue()
    {
        var documents = new InMemoryDocumentStore();
        var events = new RecordingEventPublisher();
        await documents.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = "contrib-1",
                ["householdId"] = "h1",
                ["promptCadence"] = new JObject { ["c1"] = "special-occasions" },
            }
        );

        var emitted = await new CadenceEventService(documents, events).EmitDueAsync();

        Assert.Empty(emitted);
        Assert.Empty(events.Events);
    }
}
