using System.Net;
using System.Text;
using MemoryWell.Api.Services;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Api.Tests;

public sealed class UpstreamProxyTests
{
    [Fact]
    public async Task ForwardsToConfiguredServicesBaseUrl()
    {
        var handler = new CapturingHandler();
        var proxy = CreateProxy(
            new Dictionary<string, string?>
            {
                ["SERVICES_BASE_URL"] = "https://services.example.test/",
            },
            handler);

        var result = await proxy.ForwardAsync(
            "services",
            "/households",
            HttpMethod.Get,
            CreateRequest().HttpContext.Request,
            CancellationToken.None);

        Assert.Equal(200, (result as IStatusCodeHttpResult)?.StatusCode);
        Assert.Equal("https://services.example.test/households?householdId=h1", handler.RequestUri?.ToString());
    }

    [Fact]
    public async Task ForwardsToConfiguredFunctionsBaseUrlWithQueryOverride()
    {
        var handler = new CapturingHandler();
        var proxy = CreateProxy(
            new Dictionary<string, string?>
            {
                ["FUNCTIONS_BASE_URL"] = "https://functions.example.test",
            },
            handler);

        await proxy.ForwardAsync(
            "functions",
            "/api/invites/claim",
            HttpMethod.Post,
            CreateRequest().HttpContext.Request,
            CancellationToken.None,
            new QueryString().Add("token", "code-1"));

        Assert.Equal(
            "https://functions.example.test/api/invites/claim?token=code-1",
            handler.RequestUri?.ToString());
    }

    [Fact]
    public async Task MissingBaseUrlFailsClearlyInsteadOfUsingLocalhostFallback()
    {
        var proxy = CreateProxy(new Dictionary<string, string?>(), new CapturingHandler());

        var exception = await Assert.ThrowsAsync<InvalidOperationException>(() =>
            proxy.ForwardAsync(
                "services",
                "/households",
                HttpMethod.Get,
                CreateRequest().HttpContext.Request,
                CancellationToken.None));

        Assert.Contains("SERVICES_BASE_URL", exception.Message);
    }

    [Theory]
    [InlineData("not-a-url")]
    [InlineData("ftp://services.example.test")]
    [InlineData("https:///missing-host")]
    public async Task InvalidBaseUrlIsRejected(string baseUrl)
    {
        var proxy = CreateProxy(
            new Dictionary<string, string?> { ["FUNCTIONS_BASE_URL"] = baseUrl },
            new CapturingHandler());

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            proxy.ForwardAsync(
                "functions",
                "/api/invites/claim",
                HttpMethod.Get,
                CreateRequest().HttpContext.Request,
                CancellationToken.None));
    }

    private static DefaultHttpContext CreateRequest()
    {
        var context = new DefaultHttpContext();
        context.Request.Method = "GET";
        context.Request.Scheme = "https";
        context.Request.Host = new HostString("api.example.test");
        context.Request.Path = "/households";
        context.Request.QueryString = new QueryString("?householdId=h1");
        return context;
    }

    private static UpstreamProxy CreateProxy(
        IReadOnlyDictionary<string, string?> values,
        HttpMessageHandler handler)
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(values)
            .Build();
        return new UpstreamProxy(new SingleHandlerFactory(handler), configuration);
    }

    private sealed class SingleHandlerFactory(HttpMessageHandler handler) : IHttpClientFactory
    {
        public HttpClient CreateClient(string name) => new(handler, disposeHandler: false);
    }

    private sealed class CapturingHandler : HttpMessageHandler
    {
        public Uri? RequestUri { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            RequestUri = request.RequestUri;
            return Task.FromResult(
                new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new StringContent("{\"ok\":true}", Encoding.UTF8, "application/json"),
                });
        }
    }
}
