using System.Net;
using System.Security.Claims;
using MemoryWell.Bff.Functions;
using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffReviewFunctionTests
{
    private const string FlagId = "flag-route-1";
    private const string HouseholdId = "h1";
    private const string ContributorId = "contrib-route-1";
    private const string ChronicleId = "c1";

    private static async Task<InMemoryBffCosmosStore> SeedAsync()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedMembershipAsync(
            store,
            HouseholdId,
            "owner-1",
            "Owner",
            "owner-membership-route"
        );
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = ChronicleId,
                ["householdId"] = HouseholdId,
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "contributors",
            new JObject
            {
                ["id"] = ContributorId,
                ["householdId"] = HouseholdId,
                ["displayAlias"] = new JObject { [ChronicleId] = "Auntie" },
            },
            CancellationToken.None
        );
        await store.UpsertAsync(
            "flags",
            new JObject
            {
                ["id"] = FlagId,
                ["householdId"] = HouseholdId,
                ["chronicleId"] = ChronicleId,
                ["contributorId"] = ContributorId,
                ["type"] = "alias",
                ["status"] = "pending",
                ["requestedAlias"] = "Aunt",
            },
            CancellationToken.None
        );
        return store;
    }

    private static BffFunctions CreateFunctions(InMemoryBffCosmosStore store) =>
        new(
            new BffCrudService(store),
            new BffReviewService(store, new BffAuthorizationService(store)),
            new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"))
        );

    private static AuthenticatedPrincipal Owner() => BffTestHelpers.Principal("owner-1");

    private static FakeRequest Request(string method, Dictionary<string, string>? headers = null) =>
        new(
            method,
            headers
                ?? new Dictionary<string, string>
                {
                    [PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(Owner()),
                },
            $"https://example.test/api/review/alias/{FlagId}/apply"
        );

    [Fact]
    public async Task PostRouteAppliesAliasThroughSingleEndpoint()
    {
        var store = await SeedAsync();
        var functions = CreateFunctions(store);
        var request = Request(
            "POST",
            new Dictionary<string, string>
            {
                [PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(Owner()),
                ["Origin"] = "https://family.example",
            }
        );

        var response = await functions.ReviewAliasApply(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal(
            "https://family.example",
            response.Headers.GetValues("Access-Control-Allow-Origin").Single()
        );
        response.Body.Position = 0;
        using var reader = new StreamReader(response.Body);
        var body = JObject.Parse(await reader.ReadToEndAsync());
        Assert.Equal("approved", body["status"]?.Value<string>());
    }

    [Fact]
    public async Task OptionsRouteReturnsNoContentWithCors()
    {
        var store = await SeedAsync();
        var functions = CreateFunctions(store);
        var request = Request(
            "OPTIONS",
            new Dictionary<string, string> { ["Origin"] = "https://family.example" }
        );

        var response = await functions.ReviewAliasApply(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.NoContent, response.StatusCode);
        Assert.Equal(
            "https://family.example",
            response.Headers.GetValues("Access-Control-Allow-Origin").Single()
        );
    }

    [Fact]
    public async Task UnauthenticatedPostReturnsUnauthorized()
    {
        var store = await SeedAsync();
        var functions = CreateFunctions(store);
        var request = Request("POST", new Dictionary<string, string>());

        var response = await functions.ReviewAliasApply(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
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

    private sealed class FakeRequest : HttpRequestData
    {
        private readonly HttpHeadersCollection _headers = new();

        public FakeRequest(string method, Dictionary<string, string> headers, string url)
            : base(new FakeFunctionContext())
        {
            Method = method;
            Url = new Uri(url);
            foreach (var header in headers)
                _headers.Add(header.Key, header.Value);
        }

        public override Stream Body => Stream.Null;
        public override HttpHeadersCollection Headers => _headers;
        public override IReadOnlyCollection<IHttpCookie> Cookies => [];
        public override Uri Url { get; }
        public override IEnumerable<ClaimsIdentity> Identities => [];
        public override string Method { get; }

        public override HttpResponseData CreateResponse() => new FakeResponse(FunctionContext);
    }

    private sealed class FakeResponse : HttpResponseData
    {
        public FakeResponse(FunctionContext functionContext)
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
