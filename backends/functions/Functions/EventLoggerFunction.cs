using System.Net;
using System.Text.Json;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class EventLoggerFunction(ILogger<EventLoggerFunction> logger)
{
    [Function("event_logger")]
    public async Task<HttpResponseData> Run(
        [HttpTrigger(AuthorizationLevel.Anonymous, "post", Route = "log")] HttpRequestData request,
        CancellationToken cancellationToken)
    {
        var body = await request.ReadAsStringAsync();
        if (string.IsNullOrEmpty(body))
            return await WriteTextAsync(request, HttpStatusCode.BadRequest, "Empty body", cancellationToken);

        JsonDocument document;
        try
        {
            document = JsonDocument.Parse(body);
        }
        catch (JsonException exception)
        {
            logger.LogError(exception, "Invalid JSON received by the Event Grid endpoint");
            return await WriteTextAsync(request, HttpStatusCode.BadRequest, "Invalid JSON", cancellationToken);
        }

        using (document)
        {
            var events = document.RootElement.ValueKind == JsonValueKind.Array
                ? document.RootElement.EnumerateArray().ToArray()
                : [document.RootElement];

            foreach (var eventElement in events)
            {
                var validationCode = FunctionBehavior.EventGridValidationCode(eventElement);
                if (!string.IsNullOrWhiteSpace(validationCode))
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

                var eventType = ReadString(eventElement, "eventType") ?? "unknown";
                var subject = ReadString(eventElement, "subject") ?? "";
                var eventId = ReadString(eventElement, "id") ?? "";
                var data = eventElement.ValueKind == JsonValueKind.Object
                    && eventElement.TryGetProperty("data", out var dataElement)
                        ? dataElement.GetRawText()
                        : "{}";
                if (logger.IsEnabled(LogLevel.Information))
                {
                    logger.LogInformation(
                        "Event received | type={EventType} | subject={Subject} | id={EventId} | data={Data}",
                        eventType,
                        subject,
                        eventId,
                        data);
                }
            }
        }

        return await WriteTextAsync(request, HttpStatusCode.OK, "OK", cancellationToken);
    }

    private static string? ReadString(JsonElement element, string property) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(property, out var value)
        && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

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
