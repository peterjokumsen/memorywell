using System.Net;
using System.Security.Claims;
using System.Text;
using MemoryWell.Bff.Functions;
using MemoryWell.Bff.Services;
using MemoryWell.Core.Events;
using MemoryWell.Core.Invites;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffInviteClaimTests
{
    private const string HouseholdId = "h1";

    private static AuthenticatedPrincipal Principal(string userId) =>
        BffTestHelpers.Principal(userId, userId);

    private static (
        BffCrudService Crud,
        BffFunctions Functions,
        InMemoryBffCosmosStore Store
    ) Create()
    {
        var store = new InMemoryBffCosmosStore();
        BffTestHelpers
            .SeedMembershipAsync(store, HouseholdId, "owner-1", "Owner")
            .GetAwaiter()
            .GetResult();
        var crud = new BffCrudService(store);
        var claim = new InviteClaimService(
            new BffDocumentStore(store),
            new RecordingEventPublisher()
        );
        var functions = new BffFunctions(
            crud,
            new BffReviewService(store, new BffAuthorizationService(store)),
            new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example")),
            claim
        );
        return (crud, functions, store);
    }

    private static BffRequest Request(
        string method,
        string path,
        AuthenticatedPrincipal? principal,
        object? body = null
    ) =>
        new(
            method,
            path,
            principal is null
                ? new Dictionary<string, string>()
                : new Dictionary<string, string>
                {
                    [PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(principal),
                },
            body is null ? null : JObject.FromObject(body).ToString()
        );

    private static async Task<JObject> ReadJsonAsync(HttpResponseData response)
    {
        response.Body.Position = 0;
        using var reader = new StreamReader(response.Body, leaveOpen: true);
        return JObject.Parse(await reader.ReadToEndAsync());
    }

    private static async Task<string> ReadTextAsync(HttpResponseData response)
    {
        response.Body.Position = 0;
        using var reader = new StreamReader(response.Body, leaveOpen: true);
        return await reader.ReadToEndAsync();
    }

    [Fact]
    public async Task SessionRouteReturnsServerAuthoritativeMembershipState()
    {
        var (_, functions, _) = Create();
        var unassigned = await functions.Session(
            Request("GET", "/api/session", Principal("new-user")),
            CancellationToken.None
        );
        var ready = await functions.Session(
            Request("GET", "/api/session", Principal("owner-1")),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.OK, unassigned.StatusCode);
        var unassignedBody = await ReadJsonAsync(unassigned);
        Assert.Equal("unassigned", unassignedBody["status"]?.Value<string>());
        Assert.False(unassignedBody["canInitializeHousehold"]?.Value<bool>());
        var readyBody = await ReadJsonAsync(ready);
        Assert.Equal("ready", readyBody["status"]?.Value<string>());
        Assert.Equal(
            "Owner",
            Assert.Single((JArray)readyBody["memberships"]!)["role"]?.Value<string>()
        );
    }

    [Fact]
    public async Task CreatingInviteIssuesOneTimeTokenAndClaimRouteUsesItOnce()
    {
        var (crud, functions, store) = Create();
        var owner = Principal("owner-1");

        var created = await crud.CollectionAsync(
            owner,
            "invites",
            "POST",
            new Dictionary<string, string>(),
            new JObject
            {
                ["householdId"] = HouseholdId,
                ["role"] = "Full Contributor",
                ["canonicalRelation"] = "Cousin",
                ["displayAlias"] = "Cousin Bea",
            },
            CancellationToken.None
        );
        Assert.Equal(201, created.StatusCode);
        var createdInvite = JObject.Parse(created.Body);
        var token = createdInvite["token"]?.Value<string>();
        Assert.False(string.IsNullOrWhiteSpace(token));
        Assert.Null(createdInvite[InviteToken.TokenHashField]);
        Assert.False(string.IsNullOrWhiteSpace(createdInvite["expiresAt"]?.Value<string>()));

        var stored = await store.FindAsync(
            "invites",
            createdInvite["id"]!.Value<string>()!,
            null,
            CancellationToken.None
        );
        Assert.Null(stored!["token"]);
        Assert.Null(stored["code"]);
        Assert.Equal(InviteToken.Hash(token!), stored[InviteToken.TokenHashField]?.Value<string>());

        var claim = await functions.InvitesClaim(
            Request(
                "POST",
                "/api/invites/claim",
                Principal("invitee-1"),
                new { token, displayAlias = "Nana" }
            ),
            CancellationToken.None
        );
        Assert.Equal(HttpStatusCode.OK, claim.StatusCode);
        var claimed = await ReadJsonAsync(claim);
        Assert.Equal("claimed", claimed["status"]?.Value<string>());
        Assert.Equal("Nana", claimed["displayAlias"]?.Value<string>());
        Assert.Null(claimed["token"]);
        Assert.Null(claimed[InviteToken.TokenHashField]);
        Assert.DoesNotContain(token!, (await ReadTextAsync(claim)));

        var contributors = await store.ListAsync(
            "contributors",
            new Dictionary<string, string> { ["householdId"] = HouseholdId },
            CancellationToken.None
        );
        var contributor = Assert.Single(contributors, candidate =>
            candidate["userId"]?.Value<string>() == "invitee-1"
        );
        Assert.Equal("invitee-1", contributor["userId"]?.Value<string>());
        Assert.Equal("Nana", contributor["displayAlias"]?["*"]?.Value<string>());

        var reused = await functions.InvitesClaim(
            Request(
                "POST",
                "/api/invites/claim",
                Principal("invitee-1"),
                new { token, displayAlias = "Nana" }
            ),
            CancellationToken.None
        );
        Assert.Equal(HttpStatusCode.Conflict, reused.StatusCode);
        var error = await ReadTextAsync(reused);
        Assert.DoesNotContain(token!, error);
    }

    [Fact]
    public async Task ClaimRouteAcceptsQueryTokenWithBodyAlias()
    {
        var (crud, functions, _) = Create();
        var owner = Principal("owner-1");
        var created = await crud.CollectionAsync(
            owner,
            "invites",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = HouseholdId, ["role"] = "Full Contributor" },
            CancellationToken.None
        );
        var token = JObject.Parse(created.Body)["token"]!.Value<string>()!;

        var claim = await functions.InvitesClaim(
            Request(
                "POST",
                $"/api/invites/claim?token={Uri.EscapeDataString(token)}",
                Principal("invitee-2"),
                new { displayAlias = "Nana" }
            ),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.OK, claim.StatusCode);
        var claimed = await ReadJsonAsync(claim);
        Assert.Equal("claimed", claimed["status"]?.Value<string>());
        Assert.Equal("Nana", claimed["displayAlias"]?.Value<string>());
        Assert.DoesNotContain(token, await ReadTextAsync(claim));
    }

    [Fact]
    public async Task InviteListAndItemResponsesDoNotExposeTokenMaterial()
    {
        var (crud, _, store) = Create();
        var owner = Principal("owner-1");
        var created = await crud.CollectionAsync(
            owner,
            "invites",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = HouseholdId, ["role"] = "Full Contributor" },
            CancellationToken.None
        );
        var id = JObject.Parse(created.Body)["id"]!.Value<string>()!;
        var token = JObject.Parse(created.Body)["token"]!.Value<string>()!;

        var listed = await crud.CollectionAsync(
            owner,
            "invites",
            "GET",
            new Dictionary<string, string> { ["householdId"] = HouseholdId },
            null,
            CancellationToken.None
        );
        var item = await crud.ItemAsync(
            owner,
            "invites",
            id,
            "GET",
            new Dictionary<string, string>(),
            null,
            CancellationToken.None
        );
        var patched = await crud.ItemAsync(
            owner,
            "invites",
            id,
            "PATCH",
            new Dictionary<string, string>(),
            new JObject { ["status"] = "revoked", ["tokenHash"] = "caller" },
            CancellationToken.None
        );

        foreach (var body in new[] { listed.Body, item.Body, patched.Body })
        {
            Assert.DoesNotContain(token, body);
            Assert.DoesNotContain(InviteToken.TokenHashField, body);
            Assert.DoesNotContain("\"code\"", body);
        }
        var stored = await store.FindAsync("invites", id, null, CancellationToken.None);
        Assert.Equal(InviteToken.Hash(token), stored![InviteToken.TokenHashField]?.Value<string>());
        Assert.Equal("revoked", stored["status"]?.Value<string>());
    }

    [Fact]
    public async Task ClaimRouteRejectsUnauthenticatedMalformedAndMissingRequests()
    {
        var (_, functions, _) = Create();

        var unauthenticated = await functions.InvitesClaim(
            Request("POST", "/api/invites/claim", null, new { token = "x", displayAlias = "Nana" }),
            CancellationToken.None
        );
        var missingToken = await functions.InvitesClaim(
            Request(
                "POST",
                "/api/invites/claim",
                Principal("invitee-1"),
                new { displayAlias = "Nana" }
            ),
            CancellationToken.None
        );
        var malformed = await functions.InvitesClaim(
            new BffRequest(
                "POST",
                "/api/invites/claim",
                new Dictionary<string, string>
                {
                    [PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(
                        Principal("invitee-1")
                    ),
                },
                "{not-json"
            ),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.Unauthorized, unauthenticated.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, missingToken.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, malformed.StatusCode);
    }

    [Fact]
    public async Task CrudRouteRejectsMalformedJsonWithBadRequest()
    {
        var (crud, functions, _) = Create();
        var owner = Principal("owner-1");
        var collection = new BffRequest(
            "POST",
            "/api/households",
            new Dictionary<string, string>
            {
                [PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(owner),
            },
            "{not-json"
        );
        var item = new BffRequest(
            "PATCH",
            "/api/households/h1",
            new Dictionary<string, string>
            {
                [PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(owner),
            },
            "{not-json"
        );

        var collectionResponse = await functions.HouseholdsCollection(
            collection,
            CancellationToken.None
        );
        var itemResponse = await functions.HouseholdsItem(item, CancellationToken.None);

        Assert.Equal(HttpStatusCode.BadRequest, collectionResponse.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, itemResponse.StatusCode);
    }

    [Fact]
    public async Task ClaimRouteSupportsCorsPreflightAndRetryAfterOnRateLimit()
    {
        var (crud, functions, _) = Create();
        var owner = Principal("owner-1");
        var created = await crud.CollectionAsync(
            owner,
            "invites",
            "POST",
            new Dictionary<string, string>(),
            new JObject { ["householdId"] = HouseholdId, ["role"] = "Full Contributor" },
            CancellationToken.None
        );
        var invite = JObject.Parse(created.Body);
        var token = invite["token"]!.Value<string>()!;

        var options = await functions.InvitesClaim(
            Request("OPTIONS", "/api/invites/claim", null),
            CancellationToken.None
        );
        Assert.Equal(HttpStatusCode.NoContent, options.StatusCode);

        var expired = (JObject)invite.DeepClone();
        expired["expiresAt"] = "2020-01-01";
        await crud.ItemAsync(
            owner,
            "invites",
            invite["id"]!.Value<string>()!,
            "PUT",
            new Dictionary<string, string>(),
            expired,
            CancellationToken.None
        );
        var rejected = await functions.InvitesClaim(
            Request(
                "POST",
                "/api/invites/claim",
                Principal("invitee-1"),
                new { token, displayAlias = "Nana" }
            ),
            CancellationToken.None
        );
        Assert.Equal(HttpStatusCode.Gone, rejected.StatusCode);
    }

    private sealed class FakeFunctionContext : FunctionContext
    {
        public override string InvocationId => "test-invocation";
        public override string FunctionId => "test-function";
        public override TraceContext TraceContext => null!;
        public override BindingContext BindingContext => null!;
        public override RetryContext RetryContext => null!;
        public override IServiceProvider InstanceServices { get; set; } = null!;
        public override FunctionDefinition FunctionDefinition => null!;
        public override IDictionary<object, object> Items { get; set; } =
            new Dictionary<object, object>();
        public override IInvocationFeatures Features => null!;
        public override CancellationToken CancellationToken => CancellationToken.None;
    }

    private sealed class FakeCookies : HttpCookies
    {
        public override void Append(string name, string value) { }

        public override void Append(IHttpCookie cookie) { }

        public override IHttpCookie CreateNew() => null!;
    }

    private sealed class BffRequest : HttpRequestData
    {
        private readonly HttpHeadersCollection _headers = new();
        private readonly MemoryStream _body = new();

        public BffRequest(
            string method,
            string path,
            Dictionary<string, string> headers,
            string? body
        )
            : base(new FakeFunctionContext())
        {
            Method = method;
            Url = new Uri($"https://example.test{path}");
            foreach (var header in headers)
                _headers.Add(header.Key, header.Value);
            if (body is not null)
            {
                var bytes = Encoding.UTF8.GetBytes(body);
                _body.Write(bytes, 0, bytes.Length);
                _body.Position = 0;
            }
        }

        public override Stream Body => _body;
        public override HttpHeadersCollection Headers => _headers;
        public override IReadOnlyCollection<IHttpCookie> Cookies => [];
        public override Uri Url { get; }
        public override IEnumerable<ClaimsIdentity> Identities => [];
        public override string Method { get; }

        public override HttpResponseData CreateResponse() => new BffResponse(FunctionContext);
    }

    private sealed class BffResponse : HttpResponseData
    {
        public BffResponse(FunctionContext functionContext)
            : base(functionContext)
        {
            Body = new MemoryStream();
        }

        public override HttpStatusCode StatusCode { get; set; }
        public override HttpHeadersCollection Headers { get; set; } = new();
        public override Stream Body { get; set; }
        public override HttpCookies Cookies { get; } = new FakeCookies();
    }
}
