using System.Net;
using System.Security.Claims;
using System.Text;
using MemoryWell.Core.Events;
using MemoryWell.Core.Invites;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using MemoryWell.Functions.Functions;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Functions.Tests;

public sealed class InviteClaimFunctionTests
{
    private sealed class FixedTimeProvider(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
    }

    private static AuthenticatedPrincipal Claimer() =>
        new(
            "invitee-1",
            "Nana",
            new HashSet<MemoryWellRole>(),
            new HashSet<string>(),
            new HashSet<string>());

    private static async Task<(HttpInviteClaimFunction Function, InMemoryDocumentStore Store, RecordingEventPublisher Events)>
        CreateAsync()
    {
        var store = new InMemoryDocumentStore();
        await store.UpsertAsync(
            "invites",
            new JObject
            {
                ["id"] = "invite-1",
                ["householdId"] = "h1",
                ["role"] = "Full Contributor",
                ["canonicalRelation"] = "Cousin",
                ["status"] = "pending",
                ["displayAlias"] = "Cousin Bea",
                ["expiresAt"] = "2027-01-01",
                ["tokenHash"] = InviteToken.Hash("secret-token"),
            });
        var events = new RecordingEventPublisher();
        var service = new InviteClaimService(
            store,
            events,
            new InviteClaimRateLimiter(),
            timeProvider: new FixedTimeProvider(new DateTimeOffset(2026, 12, 22, 12, 0, 0, TimeSpan.Zero)));
        return (new HttpInviteClaimFunction(service), store, events);
    }

    [Fact]
    public async Task ClaimsInviteFromJsonBodyAndDoesNotEchoToken()
    {
        var (function, store, events) = await CreateAsync();
        var request = new FakeHttpRequest(
            "POST",
            "https://example.test/api/invites/claim",
            Claimer(),
            """{"token":"secret-token","displayAlias":"Nana"}""");

        var response = await function.Run(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        response.Body.Position = 0;
        var body = await new StreamReader(response.Body).ReadToEndAsync();
        var json = JObject.Parse(body);
        Assert.Equal("claimed", json["status"]?.Value<string>());
        Assert.Equal("Nana", json["displayAlias"]?.Value<string>());
        Assert.DoesNotContain("secret-token", body);
        Assert.Equal("claimed", (await store.GetAsync("invites", "invite-1"))!["status"]?.Value<string>());
        Assert.Single(await store.ListAsync("contributors"));
        Assert.Contains(events.Events, item => item.EventType == "invite.claimed");
    }

    [Fact]
    public async Task ClaimsInviteFromQueryTokenWithBodyAlias()
    {
        var (function, _, _) = await CreateAsync();
        var request = new FakeHttpRequest(
            "POST",
            "https://example.test/api/invites/claim?token=secret-token",
            Claimer(),
            """{"displayAlias":"Nana"}""");

        var response = await function.Run(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task RejectsMissingPrincipalAndInvalidTokenSafely()
    {
        var (function, store, _) = await CreateAsync();
        var unauthenticated = new FakeHttpRequest(
            "POST",
            "https://example.test/api/invites/claim",
            null,
            """{"token":"secret-token","displayAlias":"Nana"}""");
        var invalid = new FakeHttpRequest(
            "POST",
            "https://example.test/api/invites/claim",
            Claimer(),
            """{"token":"wrong-token","displayAlias":"Nana"}""");

        var unauthorized = await function.Run(unauthenticated, CancellationToken.None);
        var rejected = await function.Run(invalid, CancellationToken.None);
        rejected.Body.Position = 0;
        var body = await new StreamReader(rejected.Body).ReadToEndAsync();

        Assert.Equal(HttpStatusCode.Unauthorized, unauthorized.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, rejected.StatusCode);
        Assert.DoesNotContain("wrong-token", body);
        Assert.Equal("pending", (await store.GetAsync("invites", "invite-1"))!["status"]?.Value<string>());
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
        public override IDictionary<object, object> Items { get; set; } = new Dictionary<object, object>();
        public override IInvocationFeatures Features => null!;
        public override CancellationToken CancellationToken => CancellationToken.None;
    }

    private sealed class FakeCookies : HttpCookies
    {
        public override void Append(string name, string value)
        {
        }

        public override void Append(IHttpCookie cookie)
        {
        }

        public override IHttpCookie CreateNew() => null!;
    }

    private sealed class FakeHttpRequest : HttpRequestData
    {
        private readonly HttpHeadersCollection _headers = new();
        private readonly MemoryStream _body = new();

        public FakeHttpRequest(
            string method,
            string url,
            AuthenticatedPrincipal? principal,
            string? body = null)
            : base(new FakeFunctionContext())
        {
            Method = method;
            Url = new Uri(url);
            if (principal is not null)
            {
                _headers.Add(
                    PrincipalParser.ClientPrincipalHeader,
                    PrincipalParser.Serialize(principal));
            }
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
