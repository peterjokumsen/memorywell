using System.Net;
using System.Security.Claims;
using MemoryWell.Bff.Services;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;

namespace MemoryWell.Bff.Tests;

public sealed class BffCorsPolicyTests
{
    [Fact]
    public void AllowsOnlyConfiguredOriginsAndNeverWildcard()
    {
        var policy = new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"));

        Assert.True(policy.Settings.IsAllowed("https://family.example"));
        Assert.False(policy.Settings.IsAllowed("https://evil.example"));
        Assert.Throws<InvalidOperationException>(() => CorsPolicySettings.FromValue("*"));
    }

    [Fact]
    public void AppliesExplicitCorsHeadersForAllowedPreflightOrigin()
    {
        var policy = new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example/"));
        var request = new FakeRequest(
            "OPTIONS",
            new Dictionary<string, string>
            {
                ["Origin"] = "https://family.example",
                ["Access-Control-Request-Headers"] = "content-type, authorization",
            }
        );
        var response = new FakeResponse(request.FunctionContext);

        var allowed = policy.Apply(request, response);

        Assert.True(allowed);
        Assert.Equal(
            "https://family.example",
            response.Headers.GetValues("Access-Control-Allow-Origin").Single()
        );
        Assert.Equal(
            "true",
            response.Headers.GetValues("Access-Control-Allow-Credentials").Single()
        );
        Assert.Equal("Origin", response.Headers.GetValues("Vary").Single());
        Assert.Equal(
            "GET, POST, PUT, PATCH, DELETE, OPTIONS",
            response.Headers.GetValues("Access-Control-Allow-Methods").Single()
        );
        Assert.Equal(
            "content-type, authorization",
            response.Headers.GetValues("Access-Control-Allow-Headers").Single()
        );
    }

    [Fact]
    public void RejectsDisallowedOriginButStillVariesByOrigin()
    {
        var policy = new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"));
        var request = new FakeRequest(
            "GET",
            new Dictionary<string, string> { ["Origin"] = "https://evil.example" }
        );
        var response = new FakeResponse(request.FunctionContext);

        var allowed = policy.Apply(request, response);

        Assert.False(allowed);
        Assert.Equal("Origin", response.Headers.GetValues("Vary").Single());
        Assert.False(response.Headers.Contains("Access-Control-Allow-Origin"));
    }

    [Fact]
    public void UsesDefaultAllowHeadersWhenPreflightDoesNotRequestAny()
    {
        var policy = new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"));
        var request = new FakeRequest(
            "OPTIONS",
            new Dictionary<string, string> { ["Origin"] = "https://family.example" }
        );
        var response = new FakeResponse(request.FunctionContext);

        Assert.True(policy.Apply(request, response));
        Assert.Equal(
            "Content-Type, Authorization",
            response.Headers.GetValues("Access-Control-Allow-Headers").Single()
        );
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

        public FakeRequest(string method, IReadOnlyDictionary<string, string> headers)
            : base(new FakeFunctionContext())
        {
            Method = method;
            foreach (var header in headers)
                _headers.Add(header.Key, header.Value);
        }

        public override Stream Body => Stream.Null;
        public override HttpHeadersCollection Headers => _headers;
        public override IReadOnlyCollection<IHttpCookie> Cookies => [];
        public override Uri Url => new("https://example.test/api/households");
        public override IEnumerable<ClaimsIdentity> Identities => [];
        public override string Method { get; }

        public override HttpResponseData CreateResponse() => new FakeResponse(FunctionContext);
    }

    private sealed class FakeResponse : HttpResponseData
    {
        public FakeResponse(FunctionContext functionContext)
            : base(functionContext) { }

        public override HttpStatusCode StatusCode { get; set; }
        public override HttpHeadersCollection Headers { get; set; } = new();
        public override Stream Body { get; set; } = new MemoryStream();
        public override HttpCookies Cookies { get; } = new FakeCookies();
    }
}
