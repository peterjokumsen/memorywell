using System.Text.Json;
using MemoryWell.Core.Agents;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Primitives;

namespace MemoryWell.Core.Tests;

public sealed class ChatCompletionClientTests
{
    private sealed class StubConfiguration(Dictionary<string, string?> values) : IConfiguration
    {
        public string? this[string key]
        {
            get => values.GetValueOrDefault(key);
            set => values[key] = value;
        }

        public IEnumerable<IConfigurationSection> GetChildren() => [];

        public IChangeToken GetReloadToken() => new CancellationChangeToken(CancellationToken.None);

        public IConfigurationSection GetSection(string key) => throw new NotSupportedException();
    }

    private sealed class FakeHttpMessageHandler(Func<HttpRequestMessage, string> respond)
        : HttpMessageHandler
    {
        public HttpRequestMessage? LastRequest { get; private set; }
        public string? LastBody { get; private set; }

        protected override async Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken
        )
        {
            LastRequest = request;
            LastBody = request.Content is null
                ? null
                : await request.Content.ReadAsStringAsync(cancellationToken);
            return new HttpResponseMessage(System.Net.HttpStatusCode.OK)
            {
                Content = new StringContent(respond(request)),
            };
        }
    }

    private static StubConfiguration Configured()
    {
        var values = new Dictionary<string, string?>
        {
            ["AZURE_OPENAI_ENDPOINT"] = "https://example.openai.azure.com/",
            ["AZURE_OPENAI_API_KEY"] = "test-key",
            ["AZURE_OPENAI_DEPLOYMENT"] = "chat-deployment",
            ["AZURE_OPENAI_EMBEDDING_DEPLOYMENT"] = "embedding-deployment",
        };
        return new StubConfiguration(values);
    }

    [Fact]
    public async Task ChatCompletionClientSendsConfiguredRequestAndReadsReply()
    {
        var handler = new FakeHttpMessageHandler(_ =>
            """{"choices":[{"message":{"content":"How are you?"}}]}"""
        );
        using var httpClient = new HttpClient(handler);
        using var client = new AzureOpenAiChatCompletionClient(Configured(), httpClient);

        var reply = await client.CompleteAsync(
            [new ChatMessage("system", "Be warm"), new ChatMessage("user", "Hello")],
            jsonObject: true
        );

        Assert.Equal("How are you?", reply);
        Assert.Contains(
            "/deployments/chat-deployment/",
            handler.LastRequest?.RequestUri?.AbsolutePath
        );
        Assert.Equal("test-key", handler.LastRequest?.Headers.GetValues("api-key").Single());
        Assert.Contains("\"role\":\"system\"", handler.LastBody);
        Assert.Contains("\"response_format\":{\"type\":\"json_object\"}", handler.LastBody);
    }

    [Fact]
    public async Task ChatCompletionClientThrowsWhenNotConfigured()
    {
        using var client = new AzureOpenAiChatCompletionClient(new StubConfiguration([]));

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            client.CompleteAsync([new ChatMessage("user", "Hello")], false)
        );
    }

    [Fact]
    public async Task EmbeddingClientRequestsConfiguredDimensionsAndReturnsVector()
    {
        var vector = Enumerable
            .Range(0, EmbeddingDimensions.Size)
            .Select(index => index * 0.01f)
            .ToArray();
        var handler = new FakeHttpMessageHandler(_ =>
            JsonSerializer.Serialize(new { data = new[] { new { embedding = vector } } })
        );
        using var httpClient = new HttpClient(handler);
        using var client = new AzureOpenAiEmbeddingClient(Configured(), httpClient);

        var embedding = await client.GenerateEmbeddingAsync("garden memory");

        Assert.Equal(EmbeddingDimensions.Size, embedding.Count);
        Assert.Equal(0.1f, embedding[10], precision: 3);
        Assert.Contains(
            "/deployments/embedding-deployment/",
            handler.LastRequest?.RequestUri?.AbsolutePath
        );
        Assert.Equal("test-key", handler.LastRequest?.Headers.GetValues("api-key").Single());
        Assert.Contains("\"dimensions\":1536", handler.LastBody);
        Assert.Contains("garden memory", handler.LastBody);
    }

    [Fact]
    public async Task EmbeddingClientThrowsWhenNotConfigured()
    {
        using var unconfigured = new AzureOpenAiEmbeddingClient(new StubConfiguration([]));

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            unconfigured.GenerateEmbeddingAsync("text")
        );
    }

    [Fact]
    public async Task EmbeddingClientThrowsWhenDimensionMismatches()
    {
        var wrongHandler = new FakeHttpMessageHandler(_ =>
            """{"data":[{"embedding":[0.1,0.2]}]}"""
        );
        using var httpClient = new HttpClient(wrongHandler);
        using var wrongDimensions = new AzureOpenAiEmbeddingClient(Configured(), httpClient);

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            wrongDimensions.GenerateEmbeddingAsync("text")
        );
    }
}
