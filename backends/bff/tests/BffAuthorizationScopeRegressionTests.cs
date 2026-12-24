using MemoryWell.Bff.Services;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffAuthorizationScopeRegressionTests
{
    private const string OwnerH1 = "owner-h1";
    private const string OwnerH2 = "contributor-owner-h2";
    private const string Member = "scope-member";

    private static async Task<(
        InMemoryBffCosmosStore Store,
        BffCrudService Service
    )> SeedMultiHouseholdAsync(params string[] memberRoles)
    {
        var store = new InMemoryBffCosmosStore();
        await store.UpsertAsync(
            "households",
            new JObject { ["id"] = "h1", ["name"] = "Home One" },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "households",
            new JObject { ["id"] = "h2", ["name"] = "Home Two" },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c1",
                ["householdId"] = "h1",
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c2",
                ["householdId"] = "h2",
                ["name"] = "Theo",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = OwnerH1,
                ["householdId"] = "h1",
                ["userId"] = Member,
                ["identityProvider"] = "aad",
                ["name"] = "H1 Owner",
                ["role"] = memberRoles.Length > 0 ? memberRoles[0] : "Owner",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = OwnerH2,
                ["householdId"] = "h2",
                ["userId"] = "owner-h2",
                ["identityProvider"] = "aad",
                ["name"] = "H2 Owner",
                ["role"] = "Owner",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "invites",
            new JObject
            {
                ["id"] = "invite-h2",
                ["householdId"] = "h2",
                ["role"] = "Full Contributor",
                ["status"] = "pending",
                ["canonicalRelation"] = "Cousin",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "memories",
            new JObject
            {
                ["id"] = "memory-h2",
                ["householdId"] = "h2",
                ["chronicleId"] = "c2",
                ["contributorId"] = "owner-h2",
                ["text"] = "Private household memory",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = "flag-h2",
                ["householdId"] = "h2",
                ["chronicleId"] = "c2",
                ["contributorId"] = "owner-h2",
                ["type"] = "memory",
                ["status"] = "pending",
            },
            CancellationToken.None
        );
        var service = new BffCrudService(
            store,
            new BffAuthorizationService(store),
            new TestMemoryWriter(store),
            new BffInstanceOwnerService(store)
        );
        return (store, service);
    }

    private static Dictionary<string, string> Query(string key, string value) =>
        new() { [key] = value };

    [Fact]
    public async Task QueryScopeCannotAuthorizeCrossHouseholdItemReadsOrMutations()
    {
        var (store, service) = await SeedMultiHouseholdAsync();
        var principal = BffTestHelpers.Principal(Member);
        var query = Query("householdId", "h1");

        var cases = new (string Entity, string Id, string Method, JObject? Body)[]
        {
            ("households", "h2", "GET", null),
            ("households", "h2", "PATCH", new JObject { ["name"] = "Hijacked" }),
            ("households", "h2", "DELETE", null),
            ("chronicles", "c2", "GET", null),
            ("chronicles", "c2", "PATCH", new JObject { ["name"] = "Hijacked" }),
            ("chronicles", "c2", "DELETE", null),
            ("contributors", OwnerH2, "GET", null),
            ("contributors", OwnerH2, "PATCH", new JObject { ["role"] = "Observer" }),
            ("contributors", OwnerH2, "DELETE", null),
            ("invites", "invite-h2", "GET", null),
            ("invites", "invite-h2", "PATCH", new JObject { ["status"] = "revoked" }),
            ("invites", "invite-h2", "DELETE", null),
            ("memories", "memory-h2", "GET", null),
            ("memories", "memory-h2", "PATCH", new JObject { ["isPrivate"] = true }),
            ("memories", "memory-h2", "DELETE", null),
            ("flags", "flag-h2", "GET", null),
        };

        foreach (var (entity, id, method, body) in cases)
        {
            var result = await service.ItemAsync(
                principal,
                entity,
                id,
                method,
                query,
                body,
                CancellationToken.None
            );
            Assert.True(
                result.StatusCode == 403,
                $"{method} {entity}/{id} expected 403, got {result.StatusCode}: {result.Body}"
            );
        }

        var household = await store.FindAsync("households", "h2", "h2", CancellationToken.None);
        Assert.Equal("Home Two", household!["name"]?.Value<string>());
        Assert.Null(household["isDeleted"]);
        var chronicle = await store.FindAsync("chronicles", "c2", "h2", CancellationToken.None);
        Assert.Equal("Theo", chronicle!["name"]?.Value<string>());
        Assert.Null(chronicle["isDeleted"]);
        var otherOwner = await store.FindAsync(
            "contributors",
            OwnerH2,
            "h2",
            CancellationToken.None
        );
        Assert.Equal("Owner", otherOwner!["role"]?.Value<string>());
        Assert.Null(otherOwner["isDeleted"]);
        var invite = await store.FindAsync("invites", "invite-h2", "h2", CancellationToken.None);
        Assert.Equal("pending", invite!["status"]?.Value<string>());
        Assert.Null(invite["isDeleted"]);
        var memory = await store.FindAsync("memories", "memory-h2", "c2", CancellationToken.None);
        Assert.Equal("Private household memory", memory!["text"]?.Value<string>());
        Assert.Null(memory["isPrivate"]);
        Assert.Null(memory["isDeleted"]);

        var chronicleQueryConflict = await service.ItemAsync(
            principal,
            "memories",
            "memory-h2",
            "GET",
            Query("chronicleId", "c1"),
            null,
            CancellationToken.None
        );
        Assert.Equal(403, chronicleQueryConflict.StatusCode);
    }

    [Fact]
    public async Task CollectionCreationCannotUseCallerScopeToWriteAnotherHousehold()
    {
        var (store, service) = await SeedMultiHouseholdAsync();
        var principal = BffTestHelpers.Principal(Member);

        var attempts = new (string Entity, Dictionary<string, string> Query, JObject Body)[]
        {
            (
                "chronicles",
                Query("householdId", "h1"),
                new JObject { ["householdId"] = "h2", ["name"] = "Cross household chronicle" }
            ),
            (
                "contributors",
                Query("householdId", "h1"),
                new JObject { ["householdId"] = "h2", ["name"] = "Cross household contributor" }
            ),
            (
                "invites",
                Query("householdId", "h1"),
                new JObject
                {
                    ["householdId"] = "h2",
                    ["role"] = "Full Contributor",
                    ["canonicalRelation"] = "Cousin",
                }
            ),
            (
                "memories",
                Query("householdId", "h1"),
                new JObject
                {
                    ["chronicleId"] = "c2",
                    ["contributorId"] = Member,
                    ["text"] = "Cross household memory",
                }
            ),
            (
                "memories",
                new Dictionary<string, string> { ["householdId"] = "h1", ["chronicleId"] = "c2" },
                new JObject
                {
                    ["chronicleId"] = "c1",
                    ["contributorId"] = Member,
                    ["text"] = "Conflicting chronicle query",
                }
            ),
        };

        foreach (var (entity, query, body) in attempts)
        {
            var result = await service.CollectionAsync(
                principal,
                entity,
                "POST",
                query,
                body,
                CancellationToken.None
            );
            Assert.True(
                result.StatusCode == 403,
                $"{entity} creation expected 403, got {result.StatusCode}"
            );
        }

        Assert.DoesNotContain(
            await store.ListAsync(
                "chronicles",
                new Dictionary<string, string>(),
                CancellationToken.None
            ),
            document => document["name"]?.Value<string>() == "Cross household chronicle"
        );
        Assert.DoesNotContain(
            await store.ListAsync(
                "contributors",
                new Dictionary<string, string>(),
                CancellationToken.None
            ),
            document => document["name"]?.Value<string>() == "Cross household contributor"
        );
        Assert.Single(
            await store.ListAsync(
                "invites",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );
        Assert.Single(
            await store.ListAsync(
                "memories",
                new Dictionary<string, string>(),
                CancellationToken.None
            )
        );

        var allowed = await service.CollectionAsync(
            principal,
            "memories",
            "POST",
            Query("householdId", "h1"),
            new JObject
            {
                ["chronicleId"] = "c1",
                ["contributorId"] = Member,
                ["text"] = "Own household memory",
            },
            CancellationToken.None
        );
        Assert.Equal(201, allowed.StatusCode);
    }

    [Fact]
    public async Task BodyScopeChangesAreRejectedEvenWithMembershipsInBothHouseholds()
    {
        var (store, service) = await SeedMultiHouseholdAsync();
        await BffTestHelpers.SeedMembershipAsync(store, "h2", Member, "Owner", "scope-member-h2");
        var principal = BffTestHelpers.Principal(Member);

        var attempts = new (string Entity, string Id, JObject Body)[]
        {
            ("contributors", OwnerH1, new JObject { ["householdId"] = "h2" }),
            ("chronicles", "c1", new JObject { ["householdId"] = "h2" }),
            (
                "memories",
                "memory-h2",
                new JObject { ["chronicleId"] = "c1", ["householdId"] = "h1" }
            ),
            ("invites", "invite-h2", new JObject { ["householdId"] = "h1" }),
            ("households", "h1", new JObject { ["householdId"] = "h2" }),
        };
        foreach (var (entity, id, body) in attempts)
        {
            var result = await service.ItemAsync(
                principal,
                entity,
                id,
                "PATCH",
                new Dictionary<string, string>(),
                body,
                CancellationToken.None
            );
            Assert.True(
                result.StatusCode == 403,
                $"{entity}/{id} scope change should be forbidden"
            );
        }

        var ownerH1 = await store.FindAsync("contributors", OwnerH1, "h1", CancellationToken.None);
        Assert.Equal("h1", ownerH1!["householdId"]?.Value<string>());
        var chronicle = await store.FindAsync("chronicles", "c1", "h1", CancellationToken.None);
        Assert.Equal("h1", chronicle!["householdId"]?.Value<string>());
        var memory = await store.FindAsync("memories", "memory-h2", "c2", CancellationToken.None);
        Assert.Equal("c2", memory!["chronicleId"]?.Value<string>());
        var invite = await store.FindAsync("invites", "invite-h2", "h2", CancellationToken.None);
        Assert.Equal("h2", invite!["householdId"]?.Value<string>());
        var household = await store.FindAsync("households", "h1", "h1", CancellationToken.None);
        Assert.Equal("Home One", household!["name"]?.Value<string>());
    }

    [Fact]
    public async Task VerifiedMultiHouseholdMembershipKeepsPerHouseholdPermissions()
    {
        var (store, service) = await SeedMultiHouseholdAsync("Owner");
        await BffTestHelpers.SeedMembershipAsync(
            store,
            "h2",
            Member,
            "Observer",
            "scope-observer-h2"
        );
        var principal = BffTestHelpers.Principal(Member);

        var households = await service.CollectionAsync(
            principal,
            "households",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None
        );
        Assert.Equal(200, households.StatusCode);
        Assert.Equal(
            ["h1", "h2"],
            JArray
                .Parse(households.Body)
                .Select(document => document["id"]?.Value<string>() ?? "")
                .OrderBy(id => id, StringComparer.Ordinal)
                .ToArray()
        );

        var h1Read = await service.CollectionAsync(
            principal,
            "chronicles",
            "GET",
            Query("householdId", "h1"),
            null,
            CancellationToken.None
        );
        var h2Read = await service.CollectionAsync(
            principal,
            "chronicles",
            "GET",
            Query("householdId", "h2"),
            null,
            CancellationToken.None
        );
        Assert.Equal(200, h1Read.StatusCode);
        Assert.Equal(200, h2Read.StatusCode);

        var h1Create = await service.CollectionAsync(
            principal,
            "chronicles",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h1", ["name"] = "H1 chronicle" },
            CancellationToken.None
        );
        var h2Create = await service.CollectionAsync(
            principal,
            "chronicles",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h2", ["name"] = "H2 chronicle" },
            CancellationToken.None
        );
        Assert.Equal(201, h1Create.StatusCode);
        Assert.Equal(403, h2Create.StatusCode);

        var h2Memory = await service.ItemAsync(
            principal,
            "memories",
            "memory-h2",
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None
        );
        Assert.Equal(200, h2Memory.StatusCode);
    }

    [Fact]
    public async Task MissingItemMutationUsesValidatedBodyScopeOrDeniesCallerScope()
    {
        var (store, service) = await SeedMultiHouseholdAsync();
        var principal = BffTestHelpers.Principal(Member);

        var allowedMissing = await service.ItemAsync(
            principal,
            "chronicles",
            "missing",
            "PATCH",
            Query("householdId", "h1"),
            new JObject { ["name"] = "Updated" },
            CancellationToken.None
        );
        Assert.Equal(404, allowedMissing.StatusCode);

        var crossHouseholdMissing = await service.ItemAsync(
            principal,
            "chronicles",
            "missing",
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = "h2", ["name"] = "Cross" },
            CancellationToken.None
        );
        Assert.Equal(403, crossHouseholdMissing.StatusCode);

        var conflictingScopeMissing = await service.ItemAsync(
            principal,
            "chronicles",
            "missing",
            "PATCH",
            Query("householdId", "h1"),
            new JObject { ["householdId"] = "h2", ["name"] = "Cross" },
            CancellationToken.None
        );
        Assert.Equal(403, conflictingScopeMissing.StatusCode);
        var chronicles = await store.ListAsync(
            "chronicles",
            new Dictionary<string, string>(),
            CancellationToken.None
        );
        Assert.Equal(2, chronicles.Count);
        Assert.DoesNotContain(chronicles, document =>
            document["name"]?.Value<string>() is "Updated" or "Cross"
        );
    }
}
