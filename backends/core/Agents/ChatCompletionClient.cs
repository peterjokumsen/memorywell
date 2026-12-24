using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Core.Agents;

public interface IChatCompletionClient
{
    Task<string> CompleteAsync(
        IReadOnlyList<ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default
    );
}

public interface IEmbeddingClient
{
    Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
        string text,
        CancellationToken cancellationToken = default
    );
}

public static class EmbeddingDimensions
{
    public const int Size = 1536;
}

public sealed class AzureOpenAiChatCompletionClient : IChatCompletionClient, IDisposable
{
    private readonly IConfiguration _configuration;
    private readonly HttpClient _httpClient;
    private readonly bool _ownsHttpClient;
    private readonly AiUsageTracker? _usageTracker;

    public AzureOpenAiChatCompletionClient(
        IConfiguration configuration,
        HttpClient? httpClient = null,
        AiUsageTracker? usageTracker = null
    )
    {
        _configuration = configuration;
        _usageTracker = usageTracker;
        if (httpClient is null)
        {
            _httpClient = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
            _ownsHttpClient = true;
        }
        else
        {
            _httpClient = httpClient;
        }
    }

    public async Task<string> CompleteAsync(
        IReadOnlyList<ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default
    )
    {
        var endpoint = _configuration["AZURE_OPENAI_ENDPOINT"];
        var key = _configuration["AZURE_OPENAI_API_KEY"];
        var deployment = _configuration["AZURE_OPENAI_DEPLOYMENT"] ?? "gpt-4o-mini";
        if (string.IsNullOrWhiteSpace(endpoint) || string.IsNullOrWhiteSpace(key))
            throw new InvalidOperationException("Azure OpenAI not configured");

        var context = AiCallContext.Current;
        using var lease = _usageTracker?.BeginCall(
            context?.HouseholdId,
            context?.Agent ?? "chat",
            AiUsageKind.Chat
        );
        var url =
            $"{endpoint.TrimEnd('/')}/openai/deployments/{deployment}"
            + "/chat/completions?api-version=2024-08-01-preview";
        using var request = new HttpRequestMessage(HttpMethod.Post, url);
        request.Headers.Add("api-key", key);
        request.Content = JsonContent.Create(
            new
            {
                messages = messages.Select(message => new
                {
                    role = message.Role,
                    content = message.Content,
                }),
                response_format = jsonObject ? new { type = "json_object" } : null,
            },
            options: new JsonSerializerOptions
            {
                DefaultIgnoreCondition = System
                    .Text
                    .Json
                    .Serialization
                    .JsonIgnoreCondition
                    .WhenWritingNull,
            }
        );

        using var response = await _httpClient.SendAsync(request, cancellationToken);
        response.EnsureSuccessStatusCode();

        using var document = JsonDocument.Parse(
            await response.Content.ReadAsStringAsync(cancellationToken)
        );
        var root = document.RootElement;
        if (lease is not null)
        {
            var promptTokens = 0L;
            var completionTokens = 0L;
            if (root.TryGetProperty("usage", out var usage))
            {
                promptTokens = OpenAiUsage.ReadLong(usage, "prompt_tokens");
                completionTokens = OpenAiUsage.ReadLong(usage, "completion_tokens");
            }
            lease.Complete(deployment, promptTokens, completionTokens);
        }
        return root.GetProperty("choices")[0]
            .GetProperty("message")
            .GetProperty("content")
            .GetString()
            ?? "";
    }

    public void Dispose()
    {
        if (_ownsHttpClient)
            _httpClient.Dispose();
    }
}

public sealed class AzureOpenAiEmbeddingClient : IEmbeddingClient, IDisposable
{
    private readonly IConfiguration _configuration;
    private readonly HttpClient _httpClient;
    private readonly bool _ownsHttpClient;
    private readonly AiUsageTracker? _usageTracker;

    public AzureOpenAiEmbeddingClient(
        IConfiguration configuration,
        HttpClient? httpClient = null,
        AiUsageTracker? usageTracker = null
    )
    {
        _configuration = configuration;
        _usageTracker = usageTracker;
        if (httpClient is null)
        {
            _httpClient = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
            _ownsHttpClient = true;
        }
        else
        {
            _httpClient = httpClient;
        }
    }

    public async Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
        string text,
        CancellationToken cancellationToken = default
    )
    {
        var endpoint = _configuration["AZURE_OPENAI_ENDPOINT"];
        var key = _configuration["AZURE_OPENAI_API_KEY"];
        var deployment = _configuration["AZURE_OPENAI_EMBEDDING_DEPLOYMENT"]
            ?? "text-embedding-3-small";
        if (string.IsNullOrWhiteSpace(endpoint) || string.IsNullOrWhiteSpace(key))
            throw new InvalidOperationException("Azure OpenAI embedding model not configured");

        var context = AiCallContext.Current;
        using var lease = _usageTracker?.BeginCall(
            context?.HouseholdId,
            context?.Agent ?? "embedding",
            AiUsageKind.Embedding
        );
        var url =
            $"{endpoint.TrimEnd('/')}/openai/deployments/{deployment}"
            + "/embeddings?api-version=2024-08-01-preview";
        using var request = new HttpRequestMessage(HttpMethod.Post, url);
        request.Headers.Add("api-key", key);
        request.Content = JsonContent.Create(
            new { input = text, dimensions = EmbeddingDimensions.Size }
        );

        using var response = await _httpClient.SendAsync(request, cancellationToken);
        response.EnsureSuccessStatusCode();

        using var document = JsonDocument.Parse(
            await response.Content.ReadAsStringAsync(cancellationToken)
        );
        var root = document.RootElement;
        var embedding = root.GetProperty("data")[0]
            .GetProperty("embedding")
            .EnumerateArray()
            .Select(value => value.GetSingle())
            .ToArray();
        if (embedding.Length != EmbeddingDimensions.Size)
        {
            throw new InvalidOperationException(
                $"Embedding model returned {embedding.Length} dimensions; expected {EmbeddingDimensions.Size}."
            );
        }
        if (lease is not null)
        {
            var promptTokens = root.TryGetProperty("usage", out var usage)
                ? OpenAiUsage.ReadLong(usage, "prompt_tokens")
                : 0L;
            lease.Complete(deployment, promptTokens);
        }

        return embedding;
    }

    public void Dispose()
    {
        if (_ownsHttpClient)
            _httpClient.Dispose();
    }
}

internal static class OpenAiUsage
{
    public static long ReadLong(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.TryGetInt64(out var number)
            ? number
            : 0L;
}
