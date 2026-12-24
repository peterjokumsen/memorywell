using MemoryWell.Bff.Services;
using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffCoreAdaptersTests
{
    [Fact]
    public async Task BffMemoryStoreUpsertsGetsAndListsActiveMemories()
    {
        var store = new InMemoryBffCosmosStore();
        var adapter = new BffMemoryStore(store);
        var memory = new MemoryDocument
        {
            Id = "m1",
            ChronicleId = "c1",
            ContributorId = "u1",
            Text = "A memory",
            Body = "A memory",
            CreatedAt = DateTimeOffset.UtcNow,
        };

        await adapter.UpsertAsync(memory);
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "deleted",
                ["chronicleId"] = "c1",
                ["isDeleted"] = true,
            },
            CancellationToken.None
        );

        var fetched = await adapter.GetAsync("m1", "c1");
        var listed = await adapter.ListAsync("c1");

        Assert.NotNull(fetched);
        Assert.Equal("A memory", fetched!.Text);
        Assert.Single(listed);
        Assert.Equal("m1", listed[0].Id);
    }

    [Fact]
    public async Task BffDocumentStoreReadsListsAndUpsertsDocuments()
    {
        var store = new InMemoryBffCosmosStore();
        var adapter = new BffDocumentStore(store);
        var document = new JObject
        {
            ["id"] = "flag-1",
            ["chronicleId"] = "c1",
            ["householdId"] = "h1",
            ["status"] = "pending",
        };

        await adapter.UpsertAsync("flags", document);
        var fetched = await adapter.GetAsync("flags", "flag-1", "c1");
        var listed = await adapter.ListAsync(
            "flags",
            new Dictionary<string, string> { ["chronicleId"] = "c1" }
        );

        Assert.False(
            new BffDocumentStore(new InMemoryCosmosStore { IsConfigured = false }).IsConfigured
        );
        Assert.Equal("pending", fetched?["status"]?.Value<string>());
        Assert.Single(listed);
    }
}
