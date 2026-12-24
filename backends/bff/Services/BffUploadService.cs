using System.Text;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record BffUploadFile(string FileName, string ContentType, long Size);

public sealed record BffUploadForm(IReadOnlyDictionary<string, string> Fields, BffUploadFile? File);

public sealed record BffUploadParseOutcome(BffUploadForm? Form, bool TooLarge);

public static class BffMultipartParser
{
    public const long MaxUploadBytes = 10 * 1024 * 1024;

    private const string MultipartContentType = "multipart/form-data";

    public static async Task<BffUploadParseOutcome> ParseAsync(
        string? contentType,
        Stream body,
        CancellationToken cancellationToken
    )
    {
        if (
            string.IsNullOrWhiteSpace(contentType)
            || !contentType.StartsWith(MultipartContentType, StringComparison.OrdinalIgnoreCase)
        )
        {
            return new BffUploadParseOutcome(null, false);
        }

        var boundary = ReadBoundary(contentType);
        if (string.IsNullOrWhiteSpace(boundary))
            return new BffUploadParseOutcome(null, false);

        using var buffer = new MemoryStream();
        var chunk = new byte[81920];
        long total = 0;
        int read;
        while ((read = await body.ReadAsync(chunk, cancellationToken)) > 0)
        {
            total += read;
            if (total > MaxUploadBytes)
                return new BffUploadParseOutcome(null, true);
            await buffer.WriteAsync(chunk.AsMemory(0, read), cancellationToken);
        }
        var form = ParseParts(buffer.ToArray(), Encoding.UTF8.GetBytes("--" + boundary));
        return new BffUploadParseOutcome(form, false);
    }

    private static string? ReadBoundary(string contentType)
    {
        foreach (var part in contentType.Split(';'))
        {
            var trimmed = part.Trim();
            if (!trimmed.StartsWith("boundary=", StringComparison.OrdinalIgnoreCase))
                continue;
            var value = trimmed["boundary=".Length..].Trim();
            return value.Length >= 2 && value[0] == '"' && value[^1] == '"' ? value[1..^1] : value;
        }
        return null;
    }

    private static BffUploadForm? ParseParts(byte[] bytes, byte[] delimiter)
    {
        var fields = new Dictionary<string, string>(StringComparer.Ordinal);
        BffUploadFile? file = null;
        var position = IndexOf(bytes, delimiter, 0);
        while (position >= 0)
        {
            var partStart = position + delimiter.Length;
            if (
                partStart + 1 < bytes.Length
                && bytes[partStart] == '-'
                && bytes[partStart + 1] == '-'
            )
                break;
            if (
                partStart + 1 < bytes.Length
                && bytes[partStart] == '\r'
                && bytes[partStart + 1] == '\n'
            )
                partStart += 2;
            var next = IndexOf(bytes, delimiter, partStart);
            if (next < 0)
                break;
            ParsePart(bytes.AsSpan(partStart, next - partStart).ToArray(), fields, ref file);
            position = next;
        }

        return fields.Count == 0 && file is null ? null : new BffUploadForm(fields, file);
    }

    private static void ParsePart(
        byte[] part,
        Dictionary<string, string> fields,
        ref BffUploadFile? file
    )
    {
        var separator = IndexOf(part, "\r\n\r\n"u8.ToArray(), 0);
        if (separator < 0)
            return;
        var headerText = Encoding.UTF8.GetString(part, 0, separator);
        var content = part[(separator + 4)..];
        if (content.Length >= 2 && content[^2] == '\r' && content[^1] == '\n')
            content = content[..^2];

        var disposition = HeaderValue(headerText, "Content-Disposition");
        var name = ParameterValue(disposition, "name");
        if (string.IsNullOrWhiteSpace(name))
            return;
        var fileName = ParameterValue(disposition, "filename");
        if (fileName is null)
        {
            fields[name] = Encoding.UTF8.GetString(content);
            return;
        }

        file = new BffUploadFile(
            fileName,
            HeaderValue(headerText, "Content-Type") ?? "application/octet-stream",
            content.Length
        );
    }

    private static string? HeaderValue(string headers, string name)
    {
        foreach (var line in headers.Split("\r\n"))
        {
            var colon = line.IndexOf(':');
            if (colon <= 0)
                continue;
            if (line[..colon].Trim().Equals(name, StringComparison.OrdinalIgnoreCase))
                return line[(colon + 1)..].Trim();
        }
        return null;
    }

    private static string? ParameterValue(string? header, string name)
    {
        if (string.IsNullOrWhiteSpace(header))
            return null;
        foreach (var segment in header.Split(';'))
        {
            var trimmed = segment.Trim();
            if (!trimmed.StartsWith(name + "=", StringComparison.OrdinalIgnoreCase))
                continue;
            var value = trimmed[(name.Length + 1)..].Trim();
            return value.Length >= 2 && value[0] == '"' && value[^1] == '"' ? value[1..^1] : value;
        }
        return null;
    }

    private static int IndexOf(byte[] source, byte[] pattern, int start)
    {
        if (pattern.Length == 0 || source.Length < pattern.Length)
            return -1;
        for (var i = Math.Max(0, start); i <= source.Length - pattern.Length; i++)
        {
            if (source.AsSpan(i, pattern.Length).SequenceEqual(pattern))
                return i;
        }
        return -1;
    }
}

public sealed class BffUploadService(
    IEventPublisher eventPublisher,
    BffAuthorizationService authorization
)
{
    private const string MissingFileDetail = "file is required";

    public async Task<BffResult> UploadAsync(
        AuthenticatedPrincipal? principal,
        string? contentType,
        Stream body,
        CancellationToken cancellationToken
    )
    {
        if (principal is null)
            return JsonError(401, "Unauthorized");

        var parsed = await BffMultipartParser.ParseAsync(contentType, body, cancellationToken);
        if (parsed.TooLarge)
            return JsonError(413, "Upload exceeds maximum size");
        var form = parsed.Form;
        if (form is null)
            return JsonError(422, MissingFileDetail);
        var chronicleId = form.Fields.GetValueOrDefault("chronicle_id");
        var householdId = form.Fields.GetValueOrDefault("household_id");
        var scopeDocument = new JObject();
        if (!string.IsNullOrWhiteSpace(householdId))
            scopeDocument["householdId"] = householdId;
        if (!string.IsNullOrWhiteSpace(chronicleId))
            scopeDocument["chronicleId"] = chronicleId;
        var decision = await authorization.AuthorizeAsync(
            principal,
            "uploads",
            "POST",
            householdId,
            scopeDocument,
            cancellationToken
        );
        if (!decision.Allowed)
            return JsonError(decision.StatusCode, decision.Message);
        if (form.File is null)
            return JsonError(422, MissingFileDetail);

        var file = form.File;
        var memoryId = form.Fields.GetValueOrDefault("memory_id");
        if (string.IsNullOrWhiteSpace(memoryId))
            memoryId = Guid.NewGuid().ToString();
        var eventId = Uuid5.Create($"voice.received|{memoryId}").ToString();
        await eventPublisher.PublishAsync(
            new DomainEvent(
                "voice.received",
                $"uploads/{memoryId}",
                new Dictionary<string, object?>
                {
                    ["memory_id"] = memoryId,
                    ["chronicle_id"] = form.Fields.GetValueOrDefault("chronicle_id"),
                    ["contributor_id"] = form.Fields.GetValueOrDefault("contributor_id"),
                    ["filename"] = file.FileName,
                    ["size"] = file.Size,
                    ["content_type"] = file.ContentType,
                },
                Id: eventId
            ),
            cancellationToken
        );
        return BffResult.Json(
            200,
            new JObject
            {
                ["filename"] = file.FileName,
                ["size"] = file.Size,
                ["status"] = "queued",
                ["event_id"] = eventId,
            }.ToString()
        );
    }

    private static BffResult JsonError(int status, string detail) =>
        BffResult.Json(status, new JObject { ["detail"] = detail }.ToString());
}
