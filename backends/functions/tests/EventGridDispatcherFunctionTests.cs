using System.Net;
using System.Security.Claims;
using System.Text;
using System.Text.Json;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Functions.Functions;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Microsoft.Extensions.Logging.Abstractions;

namespace MemoryWell.Functions.Tests;

public sealed class EventGridDispatcherFunctionTests
{
    private sealed class FakeChat : IChatCompletionClient
    {
        public Task<string> CompleteAsync(
            IReadOnlyList<ChatMessage> messages,
            bool jsonObject,
            CancellationToken cancellationToken = default) =>
            Task.FromResult("How are you?");
    }

    private sealed class FakeEmbedding : IEmbeddingClient
    {
        public Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
            string text,
            CancellationToken cancellationToken = default) =>
            Task.FromResult<IReadOnlyList<float>>(new float[EmbeddingDimensions.Size]);
    }

    private sealed class RecordingBus : IServiceBusPublisher
    {
        public List<string> Entities { get; } = [];

        public Task PublishAsync(
            string entity,
            IReadOnlyDictionary<string, object?> payload,
            string? messageId = null,
            CancellationToken cancellationToken = default)
        {
            Entities.Add(entity);
            return Task.CompletedTask;
        }
    }

    private static (EventGridDispatcherFunction Function, RecordingBus Bus) Create()
    {
        var bus = new RecordingBus();
        var documents = new InMemoryDocumentStore();
        var repository = new MemoryRepository(
            new InMemoryMemoryStore(),
            new InMemoryMemoryMirror(),
            attempts: 1,
            retryDelay: TimeSpan.Zero);
        var cadence = new CadencePromptService(
            documents,
            new RagMemoryRetriever(repository, new FakeEmbedding()),
            new FakeChat());
        var handlers = new EventGridHandlerService(bus, documents, cadence);
        return (
            new EventGridDispatcherFunction(handlers, NullLogger<EventGridDispatcherFunction>.Instance),
            bus);
    }

    [Fact]
    public async Task RejectsUnknownHandlerEmptyBodyAndInvalidJson()
    {
        var (function, _) = Create();

        var unknown = await function.Run(new FakeRequest(""), "unknown", CancellationToken.None);
        var empty = await function.Run(new FakeRequest(""), "memory-recorded", CancellationToken.None);
        var invalid = await function.Run(new FakeRequest("not-json"), "memory-recorded", CancellationToken.None);

        Assert.Equal(HttpStatusCode.NotFound, unknown.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, empty.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
    }

    [Fact]
    public async Task ReturnsValidationResponseForSubscriptionValidationEvent()
    {
        var (function, _) = Create();
        var request = new FakeRequest(
            """{"eventType":"Microsoft.EventGrid.SubscriptionValidationEvent","data":{"validationCode":"abc123"}}""");

        var response = await function.Run(request, "memory-recorded", CancellationToken.None);
        response.Body.Position = 0;
        using var body = JsonDocument.Parse(await new StreamReader(response.Body).ReadToEndAsync());

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("abc123", body.RootElement.GetProperty("validationResponse").GetString());
    }

    [Fact]
    public async Task ProcessesNormalEventsBeforeReturningMixedBatchValidationResponse()
    {
        var (function, bus) = Create();
        var request = new FakeRequest(
            """[{"eventType":"Microsoft.EventGrid.SubscriptionValidationEvent","data":{"validationCode":"abc123"}},{"id":"evt-1","eventType":"memory.recorded","subject":"memories/m1","data":{"memory_id":"m1"}}]""");

        var response = await function.Run(request, "memory-recorded", CancellationToken.None);
        response.Body.Position = 0;
        using var body = JsonDocument.Parse(await new StreamReader(response.Body).ReadToEndAsync());

        Assert.Equal("abc123", body.RootElement.GetProperty("validationResponse").GetString());
        Assert.Equal(["memory.recorded"], bus.Entities);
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

    private sealed class FakeRequest : HttpRequestData
    {
        private readonly HttpHeadersCollection _headers = new();

        public FakeRequest(string body)
            : base(new FakeFunctionContext())
        {
            Body = new MemoryStream(Encoding.UTF8.GetBytes(body));
        }

        public override Stream Body { get; }
        public override HttpHeadersCollection Headers => _headers;
        public override IReadOnlyCollection<IHttpCookie> Cookies => [];
        public override Uri Url => new("https://example.test/api/events/memory-recorded");
        public override IEnumerable<ClaimsIdentity> Identities => [];
        public override string Method => "POST";
        public override HttpResponseData CreateResponse() => new FakeResponse(FunctionContext);
    }

    private sealed class FakeResponse : HttpResponseData
    {
        public FakeResponse(FunctionContext functionContext)
            : base(functionContext)
        {
        }

        public override HttpStatusCode StatusCode { get; set; }
        public override HttpHeadersCollection Headers { get; set; } = new();
        public override Stream Body { get; set; } = new MemoryStream();
        public override HttpCookies Cookies { get; } = new FakeCookies();
    }
}
