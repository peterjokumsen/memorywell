using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using MemoryWell.Api.Agents;
using MemoryWell.Api.Services;

namespace MemoryWell.Api.Tests;

public sealed class ApiParityTests : IClassFixture<WebApplicationFactory<Program>>
{
    private static readonly string[] PromptMemories = ["First steps"];
    private readonly WebApplicationFactory<Program> _factory;

    public ApiParityTests(WebApplicationFactory<Program> factory)
    {
        _factory = factory.WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
                services.AddSingleton<IChatCompletionClient, StubChatCompletionClient>()));
    }

    [Fact]
    public async Task HealthAndReadyReturnOkPayloads()
    {
        using var client = _factory.CreateClient();

        var health = await client.GetFromJsonAsync<JsonElement>("/health");
        var ready = await client.GetFromJsonAsync<JsonElement>("/ready");

        Assert.Equal("ok", health.GetProperty("status").GetString());
        Assert.Equal("ok", ready.GetProperty("status").GetString());
    }

    [Fact]
    public async Task PromptEndpointKeepsSnakeCaseContractAndReturnsQuestion()
    {
        using var client = _factory.CreateClient();

        var response = await client.PostAsJsonAsync(
            "/prompts",
            new
            {
                chronicle_id = "chronicle-1",
                contributor_id = "contributor-1",
                alias = "Nana",
                memories = PromptMemories,
            });

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal(
            "How are you?",
            (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("question").GetString());
    }

    [Fact]
    public async Task MemoryEndpointsRecordAndListTheSameMemoryShape()
    {
        using var client = _factory.CreateClient();
        var chronicleId = Guid.NewGuid().ToString();

        var created = await client.PostAsJsonAsync(
            "/memories",
            new
            {
                chronicle_id = chronicleId,
                contributor_id = "contributor-1",
                alias = "Nana",
                text = "A family memory",
            });

        Assert.Equal(HttpStatusCode.OK, created.StatusCode);
        using var createdJson = JsonDocument.Parse(await created.Content.ReadAsStringAsync());
        Assert.Equal(chronicleId, createdJson.RootElement.GetProperty("chronicle_id").GetString());
        Assert.Equal("Nana", createdJson.RootElement.GetProperty("alias_at_write_time").GetString());

        var listed = await client.GetFromJsonAsync<JsonElement>($"/memories/{chronicleId}");
        Assert.Equal(1, listed.GetArrayLength());
        Assert.Equal("A family memory", listed[0].GetProperty("text").GetString());
    }

    [Fact]
    public async Task UploadReturnsFilenameSizeAndQueuedStatus()
    {
        using var client = _factory.CreateClient();
        using var content = new MultipartFormDataContent();
        content.Add(new ByteArrayContent("hello"u8.ToArray()), "file", "a.txt");

        var response = await client.PostAsync("/uploads", content);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var result = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("a.txt", result.GetProperty("filename").GetString());
        Assert.Equal(5, result.GetProperty("size").GetInt32());
        Assert.Equal("queued", result.GetProperty("status").GetString());
    }

    [Fact]
    public async Task PromptValidationAndCorsPreflightKeepFrameworkBehavior()
    {
        using var client = _factory.CreateClient();
        var invalidPrompt = await client.PostAsJsonAsync("/prompts", new { alias = "Nana" });
        using var preflight = new HttpRequestMessage(HttpMethod.Options, "/health");
        preflight.Headers.Add("Origin", "https://family.example");
        preflight.Headers.Add("Access-Control-Request-Method", "POST");

        var cors = await client.SendAsync(preflight);

        Assert.Equal((HttpStatusCode)422, invalidPrompt.StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, cors.StatusCode);
        Assert.Equal("https://family.example", cors.Headers.GetValues("Access-Control-Allow-Origin").Single());
    }

    [Fact]
    public async Task RequiredStringFieldsMayBeEmptyAsTheyWereInPydanticContracts()
    {
        using var client = _factory.CreateClient();

        var prompt = await client.PostAsJsonAsync(
            "/prompts",
            new { chronicle_id = "", contributor_id = "", alias = "", memories = Array.Empty<string>() });
        var memory = await client.PostAsJsonAsync(
            "/memories",
            new { chronicle_id = "", contributor_id = "", alias = "", text = "" });

        Assert.Equal(HttpStatusCode.OK, prompt.StatusCode);
        Assert.Equal(HttpStatusCode.OK, memory.StatusCode);
    }

    [Fact]
    public async Task OpenApiDocumentIncludesTheMigratedAgentRoutes()
    {
        using var client = _factory.CreateClient();
        using var response = await client.GetAsync("/openapi.json");
        using var document = JsonDocument.Parse(await response.Content.ReadAsStringAsync());

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(document.RootElement.TryGetProperty("openapi", out _));
        Assert.True(document.RootElement.GetProperty("paths").TryGetProperty("/prompts", out _));
    }
}

public sealed class StubChatCompletionClient : IChatCompletionClient
{
    public Task<string> CompleteAsync(
        IReadOnlyList<ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default)
    {
        if (jsonObject)
        {
            return Task.FromResult(
                """{"topic":"family","milestone":null,"date":null,"aliasChangeRequested":false,"requestedAlias":null}""");
        }

        return Task.FromResult("How are you?");
    }
}
