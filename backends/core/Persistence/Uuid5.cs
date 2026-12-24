using System.Security.Cryptography;
using System.Text;

namespace MemoryWell.Core.Persistence;

public static class Uuid5
{
    // RFC 4122 URL namespace
    private static readonly byte[] NamespaceUrl =
    [
        0x6b,
        0xa7,
        0xb8,
        0x11,
        0x9d,
        0xad,
        0x11,
        0xd1,
        0x80,
        0xb4,
        0x00,
        0xc0,
        0x4f,
        0xd4,
        0x30,
        0xc8,
    ];

    public static Guid Create(string name)
    {
        var nameBytes = Encoding.UTF8.GetBytes(name);
        var input = new byte[NamespaceUrl.Length + nameBytes.Length];
        Buffer.BlockCopy(NamespaceUrl, 0, input, 0, NamespaceUrl.Length);
        Buffer.BlockCopy(nameBytes, 0, input, NamespaceUrl.Length, nameBytes.Length);
        // RFC 4122 UUID v5 is SHA-1 based and must match the Go seed/mirror IDs;
        // this is a stable identifier hash, not used for password or signature security.
#pragma warning disable S4790
        var hash = SHA1.HashData(input);
#pragma warning restore S4790
        var bytes = new byte[16];
        Array.Copy(hash, bytes, 16);
        bytes[6] = (byte)((bytes[6] & 0x0f) | 0x50);
        bytes[8] = (byte)((bytes[8] & 0x3f) | 0x80);
        // Format the RFC 4122 bytes as a canonical UUID string so the Guid
        // matches the Go seed/mirror value rather than Guid's little-endian
        // byte constructor interpretation.
        var hex = Convert.ToHexString(bytes);
        return Guid.Parse($"{hex[..8]}-{hex[8..12]}-{hex[12..16]}-{hex[16..20]}-{hex[20..]}");
    }
}
