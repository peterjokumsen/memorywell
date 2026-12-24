using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace MemoryWell.Core.Invites;

/// <summary>
/// Secure invite token helpers. Only the SHA-256 hash of a token is ever
/// persisted; the plaintext token is returned once when an invite is issued.
/// Tokens are high-entropy random values and are never logged or echoed in
/// errors.
/// </summary>
public static class InviteToken
{
    public const string TokenHashField = "tokenHash";
    public const int MaxLength = 256;
    public const int DefaultExpiryDays = 14;

    public static string Generate()
    {
        Span<byte> bytes = stackalloc byte[32];
        RandomNumberGenerator.Fill(bytes);
        return Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');
    }

    public static string? Normalize(string? value)
    {
        if (string.IsNullOrWhiteSpace(value))
            return null;
        var trimmed = value.Trim();
        return trimmed.Length > MaxLength ? null : trimmed;
    }

    public static string Hash(string token)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(token);
        var normalized = token.Trim();
        return Convert
            .ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(normalized)))
            .ToLowerInvariant();
    }

    public static bool Matches(string token, string? storedHash)
    {
        if (string.IsNullOrWhiteSpace(storedHash))
            return false;
        var computed = Encoding.ASCII.GetBytes(Hash(token));
        var stored = Encoding.ASCII.GetBytes(storedHash.Trim().ToLowerInvariant());
        return stored.Length == computed.Length
            && CryptographicOperations.FixedTimeEquals(computed, stored);
    }

    public static bool MatchesLegacyPlaintext(string token, string? stored)
    {
        if (string.IsNullOrWhiteSpace(stored))
            return false;
        var computed = Encoding.UTF8.GetBytes(token.Trim());
        var legacy = Encoding.UTF8.GetBytes(stored.Trim());
        return computed.Length == legacy.Length
            && CryptographicOperations.FixedTimeEquals(computed, legacy);
    }

    public static bool TryResolveExpiry(
        string? raw,
        DateTimeOffset now,
        out DateTimeOffset expiresAt,
        out string normalized
    )
    {
        if (string.IsNullOrWhiteSpace(raw))
        {
            var defaultDate = DateOnly.FromDateTime(
                now.UtcDateTime.Date.AddDays(DefaultExpiryDays)
            );
            normalized = defaultDate.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            expiresAt = EndOfUtcDay(defaultDate);
            return true;
        }

        var trimmed = raw.Trim();
        if (
            DateOnly.TryParseExact(
                trimmed,
                "yyyy-MM-dd",
                CultureInfo.InvariantCulture,
                DateTimeStyles.None,
                out var date
            )
        )
        {
            normalized = trimmed;
            expiresAt = EndOfUtcDay(date);
            return true;
        }

        if (
            DateTimeOffset.TryParse(
                trimmed,
                CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,
                out var timestamp
            )
        )
        {
            normalized = trimmed;
            expiresAt = timestamp;
            return true;
        }

        expiresAt = default;
        normalized = "";
        return false;
    }

    private static DateTimeOffset EndOfUtcDay(DateOnly date) =>
        new(date.ToDateTime(new TimeOnly(23, 59, 59, 999), DateTimeKind.Utc), TimeSpan.Zero);
}
