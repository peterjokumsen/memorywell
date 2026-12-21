using System.Net;
using System.Text.Json;
using MemoryWell.Core.Events;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class EventGridDispatcherFunction(
    EventGridHandlerService handlers,
    ILogger<EventGridDispatcherFunction> logger)
{
    [Function("event_grid_dispatch")]
    public async Task<HttpResponseData> Run(
        [HttpTrigger(AuthorizationLevel.Function, "post", Route = "events/{handler}")] HttpRequestData request,
        string handler,
        CancellationToken cancellationToken)
    {
        if (!EventGridHandlerService.IsKnownHandler(handler))
            return await WriteTextAsync(request, HttpStatusCode.NotFound, "Unknown handler", cancellationToken);

        var body = await request.ReadAsStringAsync();
        if (string.IsNullOrWhiteSpace(body))
            return await WriteTextAsync(request, HttpStatusCode.BadRequest, "Empty body", cancellationToken);

        JsonDocument document;
        try
        {
            document = JsonDocument.Parse(body);
        }
        catch (JsonException exception)
        {
            logger.LogError(exception, "Invalid JSON received by the Event Grid handler {Handler}", handler);
            return await WriteTextAsync(request, HttpStatusCode.BadRequest, "Invalid JSON", cancellationToken);
        }

        using (document)
        {
            var events = document.RootElement.ValueKind == JsonValueKind.Array
                ? document.RootElement.EnumerateArray().ToArray()
                : [document.RootElement];

            string? validationCode = null;
            foreach (var eventElement in events)
            {
                var code = FunctionBehavior.EventGridValidationCode(eventElement);
                if (!string.IsNullOrWhiteSpace(code))
                    validationCode ??= code;
                else
                    await handlers.HandleAsync(handler, eventElement, cancellationToken);
            }

            if (validationCode is not null)
            {
                if (logger.IsEnabled(LogLevel.Information))
                    logger.LogInformation("Event Grid validation request received: {ValidationCode}", validationCode);
                var validation = request.CreateResponse(HttpStatusCode.OK);
                validation.Headers.Add("Content-Type", "application/json");
                await validation.WriteStringAsync(
                    JsonSerializer.Serialize(new { validationResponse = validationCode }),
                    cancellationToken);
                return validation;
            }
        }

        return await WriteTextAsync(request, HttpStatusCode.OK, "OK", cancellationToken);
    }

    private static async Task<HttpResponseData> WriteTextAsync(
        HttpRequestData request,
        HttpStatusCode status,
        string body,
        CancellationToken cancellationToken)
    {
        var response = request.CreateResponse(status);
        if (body.Length > 0)
            await response.WriteStringAsync(body, cancellationToken);
        return response;
    }
}
