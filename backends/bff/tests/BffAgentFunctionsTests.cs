using System.Net;
using System.Security.Claims;
using System.Text;
using MemoryWell.Bff.Functions;
using MemoryWell.Bff.Services;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Security;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Tests;

public sealed class BffAgentFunctionsTests
{
    private static readonly string[] LegacyRoles = ["Owner"];

    private sealed class StubRetriever : IMemoryRetriever
    {
        public Task<IReadOnlyList<string>> RetrieveAsync(
            string chronicleId,
            string contributorId,
            string query,
            int topK = 5,
            string? householdId = null,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<string>>([]);
    }

    private sealed class StubChat(string response) : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) => Task.FromResult(response);
    }

    private static AuthenticatedPrincipal Principal(string userId = "user-1") =>
        BffTestHelpers.Principal(userId, userId);

    private static InMemoryBffCosmosStore SeededStore()
    {
        var store = new InMemoryBffCosmosStore();
        store
            .UpsertAsync(
                "chronicles",
                new JObject
                {
                    ["id"] = "c1",
                    ["householdId"] = "h1",
                    ["name"] = "Mila",
                },
                CancellationToken.None
            )
            .GetAwaiter()
            .GetResult();
        store
            .UpsertAsync(
                "chronicles",
                new JObject
                {
                    ["id"] = "chron-1",
                    ["householdId"] = "h1",
                    ["name"] = "Mila",
                },
                CancellationToken.None
            )
            .GetAwaiter()
            .GetResult();
        store
            .UpsertAsync(
                "chronicles",
                new JObject
                {
                    ["id"] = "c2",
                    ["householdId"] = "h2",
                    ["name"] = "Other",
                },
                CancellationToken.None
            )
            .GetAwaiter()
            .GetResult();
        BffTestHelpers.SeedMembershipAsync(store, "h1", "user-1", "Owner").GetAwaiter().GetResult();
        BffTestHelpers
            .SeedMembershipAsync(store, "h1", "observer-1", "Observer")
            .GetAwaiter()
            .GetResult();
        return store;
    }

    private static BffPromptService PromptService(
        IChatCompletionClient? chat = null,
        IBffCosmosStore? store = null
    ) =>
        new(
            new PromptContextService(new StubRetriever()),
            chat ?? new StubChat("How are you?"),
            new BffAuthorizationService(store ?? SeededStore())
        );

    private static BffAgentFunctions AgentFunctions(
        BffPromptService? promptService = null,
        RecordingEventPublisher? events = null,
        IBffCosmosStore? store = null
    ) =>
        new(
            promptService ?? PromptService(store: store),
            new BffUploadService(
                events ?? new RecordingEventPublisher(),
                new BffAuthorizationService(store ?? SeededStore())
            ),
            new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"))
        );

    private static BffMemoryCompatibilityFunctions MemoryFunctions(BffCrudService crud) =>
        new(
            new BffLegacyMemoryService(crud),
            new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"))
        );

    private static FakeRequest Request(
        string method,
        string path,
        AuthenticatedPrincipal? principal,
        string? body = null,
        string? contentType = null
    )
    {
        var headers = new Dictionary<string, string>();
        if (principal is not null)
            headers[PrincipalParser.ClientPrincipalHeader] = PrincipalParser.Serialize(principal);
        if (contentType is not null)
            headers["Content-Type"] = contentType;
        return new FakeRequest(method, path, headers, body);
    }

    private static async Task<JObject> ReadJsonAsync(HttpResponseData response)
    {
        response.Body.Position = 0;
        using var reader = new StreamReader(response.Body, leaveOpen: true);
        return JObject.Parse(await reader.ReadToEndAsync());
    }

    private static string MultipartBody(
        string boundary,
        string fileName,
        string content,
        params (string Name, string Value)[] fields
    )
    {
        var builder = new StringBuilder();
        foreach (var field in fields)
        {
            builder.Append("--").Append(boundary).Append("\r\n");
            builder
                .Append("Content-Disposition: form-data; name=\"")
                .Append(field.Name)
                .Append("\"\r\n\r\n");
            builder.Append(field.Value).Append("\r\n");
        }
        builder.Append("--").Append(boundary).Append("\r\n");
        builder
            .Append("Content-Disposition: form-data; name=\"file\"; filename=\"")
            .Append(fileName)
            .Append("\"\r\n");
        builder.Append("Content-Type: text/plain\r\n\r\n").Append(content).Append("\r\n");
        builder.Append("--").Append(boundary).Append("--\r\n");
        return builder.ToString();
    }

    [Fact]
    public async Task PromptEndpointKeepsSnakeCaseContractAndReturnsQuestion()
    {
        var functions = AgentFunctions();
        var request = Request(
            "POST",
            "/api/prompts/generate",
            Principal(),
            """{"chronicle_id":"c1","contributor_id":"u1","alias":"Nana","memories":["First steps"]}"""
        );

        var response = await functions.GeneratePrompt(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("How are you?", (await ReadJsonAsync(response))["question"]?.Value<string>());
    }

    [Fact]
    public async Task PromptEndpointRejectsUnauthenticatedRolelessAndScopedCallers()
    {
        var functions = AgentFunctions();
        var body =
            """{"chronicle_id":"c1","contributor_id":"u1","alias":"Nana","memories":["m"]}""";
        var unauthenticated = await functions.GeneratePrompt(
            Request("POST", "/api/prompts/generate", null, body),
            CancellationToken.None
        );
        var unassigned = await functions.GeneratePrompt(
            Request("POST", "/api/prompts/generate", Principal("no-membership"), body),
            CancellationToken.None
        );
        var observer = await functions.GeneratePrompt(
            Request("POST", "/api/prompts/generate", Principal("observer-1"), body),
            CancellationToken.None
        );
        var wrongChronicle = await functions.GeneratePrompt(
            Request(
                "POST",
                "/api/prompts/generate",
                Principal(),
                """{"chronicle_id":"c2","contributor_id":"u1","alias":"Nana","household_id":"h1","memories":["m"]}"""
            ),
            CancellationToken.None
        );
        var legacyClaimBody =
            """{"chronicle_id":"c2","contributor_id":"u1","alias":"Nana","memories":["m"]}""";
        var legacyClaims = Convert.ToBase64String(
            System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(
                new
                {
                    identityProvider = "aad",
                    userId = "claimed-owner",
                    userDetails = "Claimed",
                    userRoles = LegacyRoles,
                    claims = new[]
                    {
                        new { typ = "roles", val = "Owner" },
                        new { typ = "householdId", val = "h2" },
                        new { typ = "chronicleId", val = "c2" },
                    },
                }
            )
        );
        var forged = new FakeRequest(
            "POST",
            "/api/prompts/generate",
            new Dictionary<string, string>
            {
                [PrincipalParser.ClientPrincipalHeader] = legacyClaims,
            },
            legacyClaimBody
        );
        var legacyClaim = await functions.GeneratePrompt(forged, CancellationToken.None);

        Assert.Equal(HttpStatusCode.Unauthorized, unauthenticated.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, unassigned.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, observer.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, wrongChronicle.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, legacyClaim.StatusCode);
    }

    [Fact]
    public async Task PromptEndpointReturns422ForInvalidAnd429ForQuotaAndAllowsEmptyRequiredStrings()
    {
        var invalidResponse = await AgentFunctions()
            .GeneratePrompt(
                Request("POST", "/api/prompts/generate", Principal(), """{"alias":"Nana"}"""),
                CancellationToken.None
            );
        Assert.Equal((HttpStatusCode)422, invalidResponse.StatusCode);

        var emptyResponse = await AgentFunctions()
            .GeneratePrompt(
                Request(
                    "POST",
                    "/api/prompts/generate",
                    Principal(),
                    """{"chronicle_id":"c1","contributor_id":"","alias":"","memories":[]}"""
                ),
                CancellationToken.None
            );
        Assert.Equal(HttpStatusCode.OK, emptyResponse.StatusCode);

        var quota = await AgentFunctions(PromptService(new QuotaChat()))
            .GeneratePrompt(
                Request(
                    "POST",
                    "/api/prompts/generate",
                    Principal(),
                    """{"chronicle_id":"c1","contributor_id":"u1","alias":"Nana","memories":["m"]}"""
                ),
                CancellationToken.None
            );
        var quotaBody = await ReadJsonAsync(quota);
        Assert.Equal((HttpStatusCode)429, quota.StatusCode);
        Assert.Equal("ai_quota_exceeded", quotaBody["code"]?.Value<string>());
        Assert.Contains("quota exceeded", quotaBody["detail"]?.Value<string>());
    }

    [Fact]
    public async Task PromptEndpointReturns400ForMalformedJson()
    {
        var response = await AgentFunctions()
            .GeneratePrompt(
                Request("POST", "/api/prompts/generate", Principal(), "{not-json"),
                CancellationToken.None
            );

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
    }

    private sealed class RecordingChat : IChatCompletionClient
    {
        public IReadOnlyList<ChatMessage>? LastMessages { get; private set; }

        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        )
        {
            LastMessages = messages;
            return Task.FromResult("What did that feel like?");
        }
    }

    private sealed class FixedRetriever : IMemoryRetriever
    {
        public Task<IReadOnlyList<string>> RetrieveAsync(
            string chronicleId,
            string contributorId,
            string query,
            int topK = 5,
            string? householdId = null,
            CancellationToken cancellationToken = default
        ) => Task.FromResult<IReadOnlyList<string>>(["First steps at the lake"]);
    }

    [Fact]
    public async Task PromptEndpointEnrichesContextAndUsesPersona()
    {
        var chat = new RecordingChat();
        var store = SeededStore();
        var service = new BffPromptService(
            new PromptContextService(new FixedRetriever()),
            chat,
            new BffAuthorizationService(store)
        );
        var response = await AgentFunctions(service, store: store)
            .GeneratePrompt(
                Request(
                    "POST",
                    "/api/prompts/generate",
                    Principal(),
                    """{"chronicle_id":"c1","contributor_id":"u1","alias":"Nana","persona":"curious-learner"}"""
                ),
                CancellationToken.None
            );

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.NotNull(chat.LastMessages);
        var messages = chat.LastMessages!;
        Assert.Contains("curious learner", messages[0].Content);
        Assert.Contains("First steps at the lake", messages[1].Content);
        Assert.Contains("Nana", messages[1].Content);
    }

    [Fact]
    public async Task RawPrincipalIdHeadersWithoutSignedPrincipalAreRejected()
    {
        var functions = AgentFunctions();
        var request = new FakeRequest(
            "POST",
            "/api/prompts/generate",
            new Dictionary<string, string>
            {
                [PrincipalParser.ClientPrincipalIdHeader] = "forged-owner",
                [PrincipalParser.ClientPrincipalNameHeader] = "Nana",
            },
            """{"chronicle_id":"c1","contributor_id":"u1","alias":"Nana","memories":["m"]}"""
        );

        var response = await functions.GeneratePrompt(request, CancellationToken.None);

        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
    }

    [Fact]
    public async Task UploadEndpointReturnsMetadataAndPublishesDeterministicEvent()
    {
        var events = new RecordingEventPublisher();
        var functions = AgentFunctions(events: events);
        const string boundary = "test-boundary";
        var body = MultipartBody(
            boundary,
            "a.txt",
            "hello",
            ("memory_id", "memo-1"),
            ("chronicle_id", "chron-1"),
            ("contributor_id", "contrib-1")
        );

        var response = await functions.Upload(
            Request(
                "POST",
                "/api/uploads",
                Principal(),
                body,
                $"multipart/form-data; boundary={boundary}"
            ),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var json = await ReadJsonAsync(response);
        Assert.Equal("a.txt", json["filename"]?.Value<string>());
        Assert.Equal(5, json["size"]?.Value<long>());
        Assert.Equal("queued", json["status"]?.Value<string>());
        var eventId = json["event_id"]?.Value<string>();
        var domainEvent = Assert.Single(events.Events, item => item.EventType == "voice.received");
        Assert.Equal(eventId, domainEvent.Id);
        Assert.Equal("uploads/memo-1", domainEvent.Subject);
        Assert.Equal("a.txt", domainEvent.Data["filename"]);
        Assert.Equal(5L, domainEvent.Data["size"]);
        Assert.Equal("chron-1", domainEvent.Data["chronicle_id"]);
    }

    [Fact]
    public async Task UploadEndpointRejectsUnauthenticatedObserverAndMissingFile()
    {
        var functions = AgentFunctions();
        var boundary = "reject-boundary";
        var observerBody = MultipartBody(
            boundary,
            "a.txt",
            "hello",
            ("chronicle_id", "chron-1"),
            ("contributor_id", "contrib-1")
        );
        var unauthenticated = await functions.Upload(
            Request(
                "POST",
                "/api/uploads",
                null,
                "{}",
                $"multipart/form-data; boundary={boundary}"
            ),
            CancellationToken.None
        );
        var observer = await functions.Upload(
            Request(
                "POST",
                "/api/uploads",
                Principal("observer-1"),
                observerBody,
                $"multipart/form-data; boundary={boundary}"
            ),
            CancellationToken.None
        );
        var noFile = await functions.Upload(
            Request("POST", "/api/uploads", Principal(), "{}", "application/json"),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.Unauthorized, unauthenticated.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, observer.StatusCode);
        Assert.Equal((HttpStatusCode)422, noFile.StatusCode);
    }

    [Fact]
    public async Task UploadEndpointRejectsOutOfScopeChronicleAndHousehold()
    {
        var events = new RecordingEventPublisher();
        var functions = AgentFunctions(events: events);
        const string boundary = "scope-boundary";
        var owner = Principal();
        var body = MultipartBody(
            boundary,
            "a.txt",
            "hello",
            ("chronicle_id", "c2"),
            ("household_id", "h1")
        );
        var wrongHouseholdBody = MultipartBody(
            boundary,
            "a.txt",
            "hello",
            ("chronicle_id", "c1"),
            ("household_id", "h2")
        );

        var wrongChronicle = await functions.Upload(
            Request(
                "POST",
                "/api/uploads",
                owner,
                body,
                $"multipart/form-data; boundary={boundary}"
            ),
            CancellationToken.None
        );
        var wrongHousehold = await functions.Upload(
            Request(
                "POST",
                "/api/uploads",
                owner,
                wrongHouseholdBody,
                $"multipart/form-data; boundary={boundary}"
            ),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.Forbidden, wrongChronicle.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, wrongHousehold.StatusCode);
        Assert.Empty(events.Events);
    }

    [Fact]
    public async Task UploadEndpointRejectsPayloadOverMaximumSize()
    {
        var events = new RecordingEventPublisher();
        var functions = AgentFunctions(events: events);
        const string boundary = "size-boundary";
        var body = MultipartBody(
            boundary,
            "large.bin",
            new string('x', (int)BffMultipartParser.MaxUploadBytes + 1),
            ("chronicle_id", "c1")
        );

        var response = await functions.Upload(
            Request(
                "POST",
                "/api/uploads",
                Principal(),
                body,
                $"multipart/form-data; boundary={boundary}"
            ),
            CancellationToken.None
        );

        Assert.Equal((HttpStatusCode)413, response.StatusCode);
        Assert.Empty(events.Events);
    }

    [Fact]
    public async Task LegacyMemoryRoutesRecordListAndPreserveVisibilityAndScope()
    {
        var store = new InMemoryBffCosmosStore();
        await BffTestHelpers.SeedMembershipAsync(store, "h1", "owner-1", "Owner");
        await BffTestHelpers.SeedMembershipAsync(store, "h2", "owner-2", "Owner");
        await store.UpsertAsync(
            "chronicles",
            new JObject
            {
                ["id"] = "c1",
                ["householdId"] = "h1",
                ["name"] = "Mila",
            },
            CancellationToken.None
        );
        var crud = new BffCrudService(
            store,
            new BffAuthorizationService(store),
            new TestMemoryWriter(store)
        );
        var functions = MemoryFunctions(crud);
        var owner = Principal("owner-1");

        var created = await functions.RecordMemory(
            Request(
                "POST",
                "/api/memories/record",
                owner,
                """{"chronicle_id":"c1","contributor_id":"owner-1","alias":"Nana","text":"A family memory","is_private":true}"""
            ),
            CancellationToken.None
        );
        var listed = await functions.ListMemories(
            Request("GET", "/api/memories/chronicle/c1", owner),
            CancellationToken.None
        );
        var unauthenticated = await functions.RecordMemory(
            Request(
                "POST",
                "/api/memories/record",
                null,
                """{"chronicle_id":"c1","contributor_id":"u","alias":"A","text":"x"}"""
            ),
            CancellationToken.None
        );
        var wrongScope = await functions.RecordMemory(
            Request(
                "POST",
                "/api/memories/record",
                Principal("owner-2"),
                """{"chronicle_id":"c1","contributor_id":"owner-2","alias":"Nana","text":"Nope"}"""
            ),
            CancellationToken.None
        );
        var missing = await functions.RecordMemory(
            Request("POST", "/api/memories/record", owner, """{"text":"missing"}"""),
            CancellationToken.None
        );
        var malformed = await functions.RecordMemory(
            Request("POST", "/api/memories/record", owner, "{not-json"),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.OK, created.StatusCode);
        var createdBody = await ReadJsonAsync(created);
        Assert.Equal("c1", createdBody["chronicle_id"]?.Value<string>());
        Assert.Equal("Nana", createdBody["alias_at_write_time"]?.Value<string>());
        Assert.True(createdBody["is_private"]?.Value<bool>());
        Assert.Equal(HttpStatusCode.OK, listed.StatusCode);
        var memories = JArray.Parse(await ReadBodyTextAsync(listed));
        Assert.Single(memories);
        Assert.Equal("A family memory", memories[0]["text"]?.Value<string>());
        Assert.Equal(HttpStatusCode.Unauthorized, unauthenticated.StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, wrongScope.StatusCode);
        Assert.Equal((HttpStatusCode)422, missing.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, malformed.StatusCode);
    }

    [Fact]
    public async Task HealthAndReadyReturnOkPayloads()
    {
        var functions = new BffHealthFunctions(
            new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example")),
            new InMemoryBffCosmosStore()
        );

        var health = await functions.Health(
            Request("GET", "/api/health", null),
            CancellationToken.None
        );
        var ready = await functions.Ready(
            Request("GET", "/api/ready", null),
            CancellationToken.None
        );

        Assert.Equal("ok", (await ReadJsonAsync(health))["status"]?.Value<string>());
        Assert.Equal("ok", (await ReadJsonAsync(ready))["status"]?.Value<string>());
    }

    [Fact]
    public async Task ReadyReturns503WhenDependencyIsNotConfigured()
    {
        var functions = new BffHealthFunctions(
            new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example")),
            new InMemoryCosmosStore { IsConfigured = false }
        );

        var ready = await functions.Ready(
            Request("GET", "/api/ready", null),
            CancellationToken.None
        );

        Assert.Equal(HttpStatusCode.ServiceUnavailable, ready.StatusCode);
        Assert.Equal("unavailable", (await ReadJsonAsync(ready))["status"]?.Value<string>());
    }

    private static async Task<string> ReadBodyTextAsync(HttpResponseData response)
    {
        response.Body.Position = 0;
        using var reader = new StreamReader(response.Body, leaveOpen: true);
        return await reader.ReadToEndAsync();
    }

    private sealed class QuotaChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default
        ) => throw new AiQuotaExceededException("hh-test", "prompter", "household-cost");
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
        private readonly MemoryStream _body = new();

        public FakeRequest(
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
