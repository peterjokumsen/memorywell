using System.Net.Http.Json;
using System.Text.Json;
using MemoryWell.Api.Agents;

namespace MemoryWell.Api.Services;

public interface IChatCompletionClient
{
    Task<string> CompleteAsync(
        IReadOnlyList<ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default);
}

public sealed class AzureOpenAiChatCompletionClient(
    IHttpClientFactory httpClientFactory,
    IConfiguration configuration) : IChatCompletionClient
{
    public async Task<string> CompleteAsync(
        IReadOnlyList<ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default)
    {
        var endpoint = configuration["AZURE_OPENAI_ENDPOINT"];
        var key = configuration["AZURE_OPENAI_API_KEY"];
        var deployment = configuration["AZURE_OPENAI_DEPLOYMENT"] ?? "gpt-4o-mini";
        if (string.IsNullOrWhiteSpace(endpoint) || string.IsNullOrWhiteSpace(key))
            throw new InvalidOperationException("Azure OpenAI not configured");

        var url = $"{endpoint.TrimEnd('/')}/openai/deployments/{deployment}"
            + "/chat/completions?api-version=2024-08-01-preview";
        using var request = new HttpRequestMessage(HttpMethod.Post, url);
        request.Headers.Add("api-key", key);
        request.Content = JsonContent.Create(new
        {
            messages = messages.Select(message => new { role = message.Role, content = message.Content }),
            response_format = jsonObject ? new { type = "json_object" } : null,
        }, options: new JsonSerializerOptions { DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull });

        using var response = await httpClientFactory.CreateClient("azure-openai")
            .SendAsync(request, cancellationToken);
        response.EnsureSuccessStatusCode();

        using var document = JsonDocument.Parse(await response.Content.ReadAsStringAsync(cancellationToken));
        return document.RootElement
            .GetProperty("choices")[0]
            .GetProperty("message")
            .GetProperty("content")
            .GetString() ?? "";
    }
}
