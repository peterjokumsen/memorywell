using MemoryWell.Core.Security;
using MemoryWell.WebBff.Services;
using MemoryWell.WebBff.Functions;
using Microsoft.Extensions.DependencyInjection;
using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Tests;

public sealed class BffCrudParityTests
{
    private static AuthenticatedPrincipal Principal(params string[] roles) =>
        new(
            "user-1",
            "Nana",
            roles.Select(role => MemoryWellRoleExtensions.Parse(role)!.Value).ToHashSet(),
            new HashSet<string>(),
            new HashSet<string>());

    private static readonly AuthenticatedPrincipal Owner = Principal("Owner");
    private static readonly AuthenticatedPrincipal Observer = Principal("Observer");
    private static readonly AuthenticatedPrincipal Contributor = Principal("Full Contributor");

    [Fact]
    public async Task CollectionCreateRequiresFieldsAndUsesServerOwnedIdentityFields()
    {
        var store = new InMemoryBffCosmosStore();
        var service = new BffCrudService(store);

        var missing = await service.CollectionAsync(
            Owner,
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["name"] = " " },
            CancellationToken.None);
        Assert.Equal(400, missing.StatusCode);
        Assert.Equal("Missing name", missing.Body);

        var created = await service.CollectionAsync(
            Owner,
            "households",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["id"] = "caller-id",
                ["createdAt"] = "caller-time",
                ["name"] = "Family",
            },
            CancellationToken.None);

        Assert.Equal(201, created.StatusCode);
        var document = JObject.Parse(created.Body);
        Assert.NotEqual("caller-id", document["id"]?.Value<string>());
        Assert.NotEqual("caller-time", document["createdAt"]?.Value<string>());
        Assert.Equal("Family", document["name"]?.Value<string>());
    }

    [Fact]
    public async Task ListFiltersDeletedDocumentsAndCanIncludeThem()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync("memories", new JObject { ["id"] = "active", ["chronicleId"] = "c1" }, CancellationToken.None);
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "deleted",
                ["chronicleId"] = "c1",
                ["isDeleted"] = true,
                ["deletedAt"] = "now",
            },
            CancellationToken.None);
        await store.UpsertAsync("memories", new JObject { ["id"] = "other", ["chronicleId"] = "c2" }, CancellationToken.None);
        var service = new BffCrudService(store);

        var visible = await service.CollectionAsync(
            Owner,
            "memories",
            "GET",
            new Dictionary<string, string> { ["chronicleId"] = "c1" },
            null,
            CancellationToken.None);
        var all = await service.CollectionAsync(
            Owner,
            "memories",
            "GET",
            new Dictionary<string, string> { ["includeDeleted"] = "true" },
            null,
            CancellationToken.None);

        Assert.Single(JArray.Parse(visible.Body));
        Assert.Equal(3, JArray.Parse(all.Body).Count);
    }

    [Fact]
    public async Task ItemUpdateDeleteAndReadPreserveSoftDeleteBehavior()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject { ["id"] = "c1", ["householdId"] = "h1", ["name"] = "Before", ["createdAt"] = "then" },
            CancellationToken.None);
        var service = new BffCrudService(store);

        var patched = await service.ItemAsync(
            Owner,
            "chronicles",
            "c1",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "After", ["createdAt"] = "overwritten" },
            CancellationToken.None);
        var deleted = await service.ItemAsync(
            Owner,
            "chronicles",
            "c1",
            "DELETE",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None);
        var hidden = await service.ItemAsync(
            Owner,
            "chronicles",
            "c1",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None);
        var included = await service.ItemAsync(
            Owner,
            "chronicles",
            "c1",
            "GET",
            new Dictionary<string, string> { ["includeDeleted"] = "true" },
            null,
            CancellationToken.None);

        Assert.Equal("then", JObject.Parse(patched.Body)["createdAt"]?.Value<string>());
        Assert.Equal(204, deleted.StatusCode);
        Assert.Equal(404, hidden.StatusCode);
        Assert.Equal(200, included.StatusCode);
    }

    [Fact]
    public async Task PutReplacesFieldsAndRetainsCreationAndPartitionData()
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c1",
                ["householdId"] = "h1",
                ["name"] = "Before",
                ["createdAt"] = "then",
                ["extra"] = "remove",
            },
            CancellationToken.None);
        var service = new BffCrudService(store);

        var result = await service.ItemAsync(
            Owner,
            "chronicles",
            "c1",
            "PUT",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "After" },
            CancellationToken.None);
        var replacement = JObject.Parse(result.Body);

        Assert.Equal(200, result.StatusCode);
        Assert.Equal("then", replacement["createdAt"]?.Value<string>());
        Assert.Equal("h1", replacement["householdId"]?.Value<string>());
        Assert.Null(replacement["extra"]);
    }

    [Fact]
    public void StoreRegistrationSelectsStoreFromEnvironmentFlag()
    {
        var inMemory = new ServiceCollection();
        inMemory.AddBffCosmosStore("1");
        var cosmos = new ServiceCollection();
        cosmos.AddBffCosmosStore(null);
        var other = new ServiceCollection();
        other.AddBffCosmosStore("0");

        Assert.Contains(
            inMemory,
            descriptor => descriptor.ServiceType == typeof(IBffCosmosStore)
                && descriptor.ImplementationType == typeof(InMemoryBffCosmosStore));
        Assert.Contains(
            cosmos,
            descriptor => descriptor.ServiceType == typeof(IBffCosmosStore)
                && descriptor.ImplementationType == typeof(CosmosEntityStore));
        Assert.Contains(
            other,
            descriptor => descriptor.ServiceType == typeof(IBffCosmosStore)
                && descriptor.ImplementationType == typeof(CosmosEntityStore));
    }

    [Fact]
    public async Task MissingItemAndUnknownFilterReturnExpectedResults()
    {
        var store = new InMemoryBffCosmosStore();
        var service = new BffCrudService(store);

        var missing = await service.ItemAsync(
            Owner,
            "chronicles",
            "missing",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None);
        var empty = await service.CollectionAsync(
            Owner,
            "chronicles",
            "GET",
            new Dictionary<string, string> { ["householdId"] = "unknown" },
            null,
            CancellationToken.None);

        Assert.Equal(404, missing.StatusCode);
        Assert.Empty(JArray.Parse(empty.Body));
    }

    [Fact]
    public async Task MissingItemMutationAuthorizesBeforeReturningNotFound()
    {
        var store = new InMemoryBffCosmosStore();
        var service = new BffCrudService(store);

        var missing = await service.ItemAsync(
            Owner,
            "chronicles",
            "missing",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Updated" },
            CancellationToken.None);
        var forbidden = await service.ItemAsync(
            Observer,
            "chronicles",
            "missing",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["name"] = "Updated" },
            CancellationToken.None);

        Assert.Equal(404, missing.StatusCode);
        Assert.Equal("Not found", missing.Body);
        Assert.Equal(403, forbidden.StatusCode);
        Assert.Equal("Forbidden", forbidden.Body);
    }

    [Fact]
    public async Task OptionsSucceedsWithoutCosmosConfigurationAndAllowsCors()
    {
        var store = new InMemoryCosmosStore { IsConfigured = false };
        var service = new BffCrudService(store);

        var result = await service.CollectionAsync(
            Owner,
            "households",
            "OPTIONS",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None);

        Assert.Equal(204, result.StatusCode);
    }

    [Fact]
    public void OpenApiContractHasCollectionAndItemRoutesForEveryEntity()
    {
        var spec = JObject.Parse(OpenApiContract.Build());

        Assert.Equal("3.0.0", spec["openapi"]?.Value<string>());
        Assert.NotNull(spec["paths"]?["/api/alias-history"]?["get"]);
        Assert.NotNull(spec["paths"]?["/api/households/{id}"]?["patch"]);
        Assert.NotNull(spec["paths"]?["/api/review/alias/{flagId}/apply"]?["post"]);
        Assert.NotNull(spec["paths"]?["/api/invites/claim"]?["post"]);
        Assert.Equal(
            "#/components/schemas/Households",
            spec["paths"]?["/api/households"]?["post"]?["requestBody"]?["content"]?["application/json"]?["schema"]?["$ref"]?.Value<string>());
    }
}

public sealed class InMemoryCosmosStore : IBffCosmosStore
{
    public Dictionary<string, List<JObject>> Items { get; } = new(StringComparer.Ordinal);

    public bool IsConfigured { get; set; } = true;

    public Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken)
    {
        var items = Items.GetValueOrDefault(entity, []);
        var result = items
            .Where(item => filters.All(filter => item[filter.Key]?.Value<string>() == filter.Value))
            .Select(item => (JObject)item.DeepClone())
            .ToArray();
        return Task.FromResult<IReadOnlyList<JObject>>(result);
    }

    public Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        var item = Items.GetValueOrDefault(entity, []).FirstOrDefault(candidate => candidate["id"]?.Value<string>() == id);
        return Task.FromResult(item is null ? null : (JObject)item.DeepClone());
    }

    public Task UpsertAsync(string entity, JObject document, CancellationToken cancellationToken)
    {
        if (!Items.TryGetValue(entity, out var items))
            Items[entity] = items = [];
        var id = document["id"]?.Value<string>();
        var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
        if (index >= 0)
            items[index] = (JObject)document.DeepClone();
        else
            items.Add((JObject)document.DeepClone());
        return Task.CompletedTask;
    }

    public Task DeleteAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        if (Items.TryGetValue(entity, out var items))
            items.RemoveAll(item => item["id"]?.Value<string>() == id);
        return Task.CompletedTask;
    }
}
