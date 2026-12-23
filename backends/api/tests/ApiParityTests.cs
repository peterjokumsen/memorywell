using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Api.Services;
using MemoryWell.Core.Security;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;

namespace MemoryWell.Api.Tests;

public sealed class ApiParityTests : IClassFixture<WebApplicationFactory<Program>>
{
    private static readonly string[] PromptMemories = ["First steps"];
    private readonly WebApplicationFactory<Program> _factory;
    private readonly WebApplicationFactory<Program> _unauthenticatedFactory;
    private readonly RecordingEventPublisher _events = new();

    public ApiParityTests(WebApplicationFactory<Program> factory)
    {
        _unauthenticatedFactory = factory.WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
            {
                services.AddSingleton<IChatCompletionClient, StubChatCompletionClient>();
                services.AddSingleton<IEmbeddingClient, StubEmbeddingClient>();
                services.AddSingleton<IEventPublisher>(_events);
            }));
        _factory = _unauthenticatedFactory.WithWebHostBuilder(builder =>
            builder.UseSetting("CORS_ALLOWED_ORIGINS", "https://family.example"));
    }

    private static HttpClient AuthenticatedClient(
        WebApplicationFactory<Program> factory,
        params string[] roles) =>
        ScopedAuthenticatedClient(factory, roles, [], []);

    private static HttpClient ScopedAuthenticatedClient(
        WebApplicationFactory<Program> factory,
        string[] roles,
        string[] householdIds,
        string[] chronicleIds)
    {
        var client = factory.CreateClient();
        var principal = new AuthenticatedPrincipal(
            "user-1",
            "Nana",
            roles.Select(role => MemoryWellRoleExtensions.Parse(role)!.Value).ToHashSet(),
            householdIds.ToHashSet(),
            chronicleIds.ToHashSet());
        client.DefaultRequestHeaders.Add(
            PrincipalParser.ClientPrincipalHeader,
            PrincipalParser.Serialize(principal));
        return client;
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
        using var client = AuthenticatedClient(_factory, "Owner");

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
    public async Task PromptEndpointRejectsHouseholdOutsidePrincipalScope()
    {
        using var client = ScopedAuthenticatedClient(_factory, ["Owner"], ["h-allowed"], []);

        var forbidden = await client.PostAsJsonAsync(
            "/prompts",
            new
            {
                chronicle_id = "chronicle-1",
                contributor_id = "contributor-1",
                alias = "Nana",
                memories = PromptMemories,
                household_id = "h-other",
            });
        var allowed = await client.PostAsJsonAsync(
            "/prompts",
            new
            {
                chronicle_id = "chronicle-1",
                contributor_id = "contributor-1",
                alias = "Nana",
                memories = PromptMemories,
                household_id = "h-allowed",
            });

        Assert.Equal(HttpStatusCode.Forbidden, forbidden.StatusCode);
        Assert.Equal(HttpStatusCode.OK, allowed.StatusCode);
    }

    [Fact]
    public async Task PromptEndpointReturns429WhenAiQuotaExceeded()
    {
        using var factory = _unauthenticatedFactory.WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
            {
                services.RemoveAll<IChatCompletionClient>();
                services.AddSingleton<IChatCompletionClient, QuotaChatCompletionClient>();
            }));
        using var client = AuthenticatedClient(factory, "Owner");

        var response = await client.PostAsJsonAsync(
            "/prompts",
            new
            {
                chronicle_id = "chronicle-1",
                contributor_id = "contributor-1",
                alias = "Nana",
                memories = PromptMemories,
            });

        Assert.Equal((HttpStatusCode)429, response.StatusCode);
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("ai_quota_exceeded", body.GetProperty("code").GetString());
        Assert.Contains("quota exceeded", body.GetProperty("detail").GetString());
    }

    [Fact]
    public async Task MemoryEndpointsRecordAndListTheSameMemoryShape()
    {
        using var client = AuthenticatedClient(_factory, "Owner");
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
    public async Task MemoryEndpointsRespectRoleAndPrivateVisibility()
    {
        using var owner = AuthenticatedClient(_factory, "Owner");
        var chronicleId = Guid.NewGuid().ToString();
        var privateMemory = await owner.PostAsJsonAsync(
            "/memories",
            new
            {
                chronicle_id = chronicleId,
                contributor_id = "user-1",
                alias = "Nana",
                text = "Private note",
                is_private = true,
            });
        var observer = await owner.GetFromJsonAsync<JsonElement>($"/memories/{chronicleId}");

        Assert.Equal(HttpStatusCode.OK, privateMemory.StatusCode);
        Assert.True(observer[0].GetProperty("is_private").GetBoolean());
        using var observerClient = AuthenticatedClient(_factory, "Observer");
        var hidden = await observerClient.GetFromJsonAsync<JsonElement>($"/memories/{chronicleId}");
        Assert.Equal(0, hidden.GetArrayLength());

        using var contributorClient = AuthenticatedClient(_factory, "Full Contributor");
        await contributorClient.PostAsJsonAsync(
            "/memories",
            new
            {
                chronicle_id = chronicleId,
                contributor_id = "user-1",
                alias = "Nana",
                text = "Contributor note",
            });
        var contributorView = await contributorClient.GetFromJsonAsync<JsonElement>($"/memories/{chronicleId}");
        Assert.Equal(2, contributorView.GetArrayLength());
        Assert.Contains(
            contributorView.EnumerateArray(),
            memory => memory.GetProperty("text").GetString() == "Contributor note");
    }

    [Fact]
    public async Task UploadReturnsFilenameSizeAndQueuedStatus()
    {
        using var client = AuthenticatedClient(_factory, "Owner");
        using var content = new MultipartFormDataContent();
        content.Add(new ByteArrayContent("hello"u8.ToArray()), "file", "a.txt");
        content.Add(new StringContent("memo-1"), "memory_id");
        content.Add(new StringContent("chron-1"), "chronicle_id");

        var response = await client.PostAsync("/uploads", content);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var result = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal("a.txt", result.GetProperty("filename").GetString());
        Assert.Equal(5, result.GetProperty("size").GetInt32());
        Assert.Equal("queued", result.GetProperty("status").GetString());
        var eventId = result.GetProperty("event_id").GetString();
        var voiceEvent = Assert.Single(_events.Events, item => item.EventType == "voice.received" && item.Id == eventId);
        Assert.Equal("uploads/memo-1", voiceEvent.Subject);
        Assert.Equal("a.txt", voiceEvent.Data["filename"]);
        Assert.Equal(5L, voiceEvent.Data["size"]);
        Assert.Equal("chron-1", voiceEvent.Data["chronicle_id"]);
    }

    [Fact]
    public async Task PromptValidationAndCorsPreflightKeepFrameworkBehavior()
    {
        using var client = AuthenticatedClient(_factory, "Owner");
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
        using var client = AuthenticatedClient(_factory, "Owner");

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
    public async Task UnauthenticatedRequestsToProductEndpointsAreRejected()
    {
        using var client = _unauthenticatedFactory.CreateClient();

        var prompt = await client.PostAsJsonAsync("/prompts", new { alias = "Nana" });
        var memory = await client.PostAsJsonAsync("/memories", new { text = "A memory" });
        var proxy = await client.GetAsync("/households");
        var health = await client.GetAsync("/health");

        Assert.Equal(HttpStatusCode.Unauthorized, prompt.StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, memory.StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, proxy.StatusCode);
        Assert.Equal(HttpStatusCode.OK, health.StatusCode);
    }

    [Fact]
    public async Task RolelessAuthenticatedPrincipalIsRejectedOnProductEndpoints()
    {
        using var client = AuthenticatedClient(_factory);

        var response = await client.GetAsync("/households");

        Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
    }

    [Fact]
    public async Task ProxyReadsEnforceOwnerOnlyEntitiesButAllowMemberReads()
    {
        using var factory = _unauthenticatedFactory.WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
            {
                services.RemoveAll<IUpstreamProxy>();
                services.AddSingleton<IUpstreamProxy, StubUpstreamProxy>();
            }));
        using var contributor = AuthenticatedClient(factory, "Full Contributor");

        var flags = await contributor.GetAsync("/flags");
        var households = await contributor.GetAsync("/households");

        Assert.Equal(HttpStatusCode.Forbidden, flags.StatusCode);
        Assert.Equal(HttpStatusCode.OK, households.StatusCode);
    }

    [Fact]
    public async Task ProxyForwardsHouseholdMemoryQueryWithoutChangingRoute()
    {
        using var factory = _unauthenticatedFactory.WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
            {
                services.RemoveAll<IUpstreamProxy>();
                services.AddSingleton<IUpstreamProxy, StubUpstreamProxy>();
            }));
        using var owner = AuthenticatedClient(factory, "Owner");

        var response = await owner.GetAsync("/memories?householdId=h1&limit=5&since=2026-01-01");
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("services", body.GetProperty("destination").GetString());
        Assert.Equal("/memories", body.GetProperty("path").GetString());
        Assert.Contains("householdId=h1", body.GetProperty("query").GetString());
    }

    [Fact]
    public async Task ProxyInviteClaimForwardsTokenAndDisplayAliasToFunctions()
    {
        using var factory = _unauthenticatedFactory.WithWebHostBuilder(builder =>
            builder.ConfigureServices(services =>
            {
                services.RemoveAll<IUpstreamProxy>();
                services.AddSingleton<IUpstreamProxy, StubUpstreamProxy>();
            }));
        using var owner = AuthenticatedClient(factory, "Owner");

        var response = await owner.PostAsJsonAsync(
            "/invites/claim",
            new { code = "code-1", displayAlias = "Nana" });
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("functions", body.GetProperty("destination").GetString());
        Assert.Equal("/api/invites/claim", body.GetProperty("path").GetString());
        Assert.Equal("POST", body.GetProperty("method").GetString());
        Assert.Contains("token=code-1", body.GetProperty("query").GetString());
        Assert.Contains("displayAlias=Nana", body.GetProperty("query").GetString());
    }

    [Fact]
    public async Task ObserverCannotWriteButCanReadMemories()
    {
        using var owner = AuthenticatedClient(_factory, "Owner");
        var chronicleId = Guid.NewGuid().ToString();
        var created = await owner.PostAsJsonAsync(
            "/memories",
            new
            {
                chronicle_id = chronicleId,
                contributor_id = "contributor-1",
                alias = "Nana",
                text = "A family memory",
            });
        Assert.Equal(HttpStatusCode.OK, created.StatusCode);

        using var observer = AuthenticatedClient(_factory, "Observer");
        var write = await observer.PostAsJsonAsync(
            "/memories",
            new
            {
                chronicle_id = chronicleId,
                contributor_id = "contributor-1",
                alias = "Nana",
                text = "Should not be allowed",
            });
        var read = await observer.GetAsync($"/memories/{chronicleId}");

        Assert.Equal(HttpStatusCode.Forbidden, write.StatusCode);
        Assert.Equal(HttpStatusCode.OK, read.StatusCode);
    }

    [Fact]
    public async Task CORSRejectsOriginsOutsideTheConfiguredAllowlist()
    {
        using var client = _unauthenticatedFactory.CreateClient();
        using var request = new HttpRequestMessage(HttpMethod.Options, "/health");
        request.Headers.Add("Origin", "https://evil.example");
        request.Headers.Add("Access-Control-Request-Method", "POST");

        var response = await client.SendAsync(request);

        Assert.False(response.Headers.Contains("Access-Control-Allow-Origin"));
    }

    [Fact]
    public async Task OpenApiDocumentIncludesTheMigratedAgentRoutes()
    {
        using var client = _unauthenticatedFactory.CreateClient();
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
                messages.Count > 0 && messages[0].Content.Contains("score", StringComparison.OrdinalIgnoreCase)
                    ? """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}"""
                    : """{"topic":"family","milestone":null,"date":null,"aliasChangeRequested":false,"requestedAlias":null}""");
        }

        return Task.FromResult("How are you?");
    }
}

public sealed class QuotaChatCompletionClient : IChatCompletionClient
{
    public Task<string> CompleteAsync(
        IReadOnlyList<ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default) =>
        throw new AiQuotaExceededException("hh-test", "prompter", "household-cost");
}

public sealed class StubUpstreamProxy : IUpstreamProxy
{
    public Task<IResult> ForwardAsync(
        string destination,
        string path,
        HttpMethod method,
        HttpRequest request,
        CancellationToken cancellationToken,
        QueryString? queryOverride = null) =>
        Task.FromResult(Results.Ok(new
        {
            destination,
            path,
            method = method.Method,
            query = (queryOverride ?? request.QueryString).Value,
        }));
}

public sealed class StubEmbeddingClient : IEmbeddingClient
{
    public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
        string text,
        CancellationToken cancellationToken = default)
    {
        var embedding = new float[EmbeddingDimensions.Size];
        embedding[0] = text.Length + 1;
        embedding[1] = 1;
        return Task.FromResult<IReadOnlyList<float>>(embedding);
    }
}
