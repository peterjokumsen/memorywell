using System.Text;
using System.Text.Json;
using Azure.Messaging.ServiceBus;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class ServiceBusTranscriptionFunction(ILogger<ServiceBusTranscriptionFunction> logger)
{
    [Function("sb_transcription")]
    public void Run(
        [ServiceBusTrigger("transcription", Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message)
    {
        var body = Encoding.UTF8.GetString(message.Body);
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation(
                "transcription job received: message_id={MessageId} bytes={BodyLength}",
                message.MessageId,
                body.Length);
        JsonDocument payload;
        try
        {
            payload = JsonDocument.Parse(body);
        }
        catch (JsonException ex)
        {
            logger.LogWarning(ex, "invalid transcription payload");
            return;
        }

        using (payload)
        {
            var root = payload.RootElement;
            var memoryId = root.TryGetProperty("memory_id", out var id) ? id.ToString() : null;
            if (logger.IsEnabled(LogLevel.Information))
                logger.LogInformation("transcribing memory {MemoryId}", memoryId);
        }

        if (body.Trim() == "fail")
            throw new InvalidOperationException("forced failure: exercise the dead-letter path");
    }
}
