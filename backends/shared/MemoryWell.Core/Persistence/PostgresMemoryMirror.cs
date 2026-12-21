using System.Security.Cryptography;
using System.Text;
using MemoryWell.Core.Agents;
using Microsoft.Extensions.Configuration;
using Npgsql;
using NpgsqlTypes;

namespace MemoryWell.Core.Persistence;

public static class Uuid5
{
    // RFC 4122 URL namespace
    private static readonly byte[] NamespaceUrl =
    [
        0x6b, 0xa7, 0xb8, 0x11, 0x9d, 0xad, 0x11, 0xd1,
        0x80, 0xb4, 0x00, 0xc0, 0x4f, 0xd4, 0x30, 0xc8,
    ];

    public static Guid Create(string name)
    {
        var nameBytes = Encoding.UTF8.GetBytes(name);
        var input = new byte[NamespaceUrl.Length + nameBytes.Length];
        Buffer.BlockCopy(NamespaceUrl, 0, input, 0, NamespaceUrl.Length);
        Buffer.BlockCopy(nameBytes, 0, input, NamespaceUrl.Length, nameBytes.Length);
        var hash = SHA1.HashData(input);
        var bytes = new byte[16];
        Array.Copy(hash, bytes, 16);
        bytes[6] = (byte)((bytes[6] & 0x0f) | 0x50);
        bytes[8] = (byte)((bytes[8] & 0x3f) | 0x80);
        return new Guid(bytes);
    }
}

public sealed class PostgresMemoryMirror : IMemoryMirror, IDisposable
{
    private const string UpsertSql = """
        INSERT INTO documents (
            id, "chronicleId", "contributorId", topic, "createdAt", embedding, metadata
        )
        VALUES ($1::uuid, $2, $3, $4, $5, $6::vector, $7::jsonb)
        ON CONFLICT (id) DO UPDATE SET
            "chronicleId"   = EXCLUDED."chronicleId",
            "contributorId" = EXCLUDED."contributorId",
            topic           = EXCLUDED.topic,
            "createdAt"     = EXCLUDED."createdAt",
            embedding       = EXCLUDED.embedding,
            metadata        = EXCLUDED.metadata
        """;

    private readonly NpgsqlDataSource? _dataSource;
    private readonly SemaphoreSlim _schemaGate = new(1, 1);
    private bool _schemaReady;

    public PostgresMemoryMirror(IConfiguration configuration)
    {
        var connectionString = configuration["POSTGRES_CONNECTION_STRING"];
        if (!string.IsNullOrWhiteSpace(connectionString))
            _dataSource = NpgsqlDataSource.Create(NormalizeConnectionString(connectionString));
    }

    /// <summary>
    /// Bicep outputs the Postgres secret as a <c>postgresql://</c> URI (shared
    /// with the Python-era tooling). Npgsql requires keyword/value form, so
    /// convert URI credentials before creating the data source.
    /// </summary>
    public static string NormalizeConnectionString(string connectionString)
    {
        if (!connectionString.StartsWith("postgres://", StringComparison.OrdinalIgnoreCase)
            && !connectionString.StartsWith("postgresql://", StringComparison.OrdinalIgnoreCase))
        {
            return connectionString;
        }

        var uri = new Uri(connectionString);
        var userInfo = uri.UserInfo.Split(':', 2);
        var builder = new NpgsqlConnectionStringBuilder
        {
            Host = uri.Host,
            Port = uri.IsDefaultPort ? 5432 : uri.Port,
            Database = uri.AbsolutePath.TrimStart('/'),
            Username = Uri.UnescapeDataString(userInfo[0]),
            Password = userInfo.Length > 1 ? Uri.UnescapeDataString(userInfo[1]) : "",
            SslMode = SslMode.Require,
        };
        return builder.ConnectionString;
    }

    public static bool IsConfiguredConnectionString(string? connectionString) =>
        !string.IsNullOrWhiteSpace(connectionString);

    public bool IsConfigured => _dataSource is not null;

    public async Task UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default)
    {
        if (_dataSource is null)
            return;

        await EnsureSchemaAsync(cancellationToken);
        await using var command = _dataSource.CreateCommand(UpsertSql);
        command.Parameters.AddWithValue(Uuid5.Create(memory.Id));
        command.Parameters.AddWithValue(memory.ChronicleId);
        command.Parameters.AddWithValue(memory.ContributorId);
        command.Parameters.AddWithValue(memory.Topic ?? "");
        command.Parameters.AddWithValue(memory.CreatedAt);
        if (memory.Embedding is { Count: > 0 })
            command.Parameters.AddWithValue(NpgsqlDbType.Text, Rag.ToPgVector(memory.Embedding));
        else
            command.Parameters.AddWithValue(NpgsqlDbType.Text, DBNull.Value);

        var metadata = System.Text.Json.JsonSerializer.Serialize(new
        {
            content = memory.Content,
            text = memory.Content,
            body = memory.Body,
            memory_id = memory.Id,
            chronicle_id = memory.ChronicleId,
            contributor_id = memory.ContributorId,
            household_id = memory.HouseholdId,
            alias_at_write_time = memory.AliasAtWriteTime,
            date = memory.Date,
            topic = memory.Topic,
            milestone = memory.Milestone,
        });
        command.Parameters.AddWithValue(NpgsqlDbType.Jsonb, metadata);
        await command.ExecuteNonQueryAsync(cancellationToken);
    }

    public void Dispose()
    {
        _dataSource?.Dispose();
        _schemaGate.Dispose();
    }

    private async Task EnsureSchemaAsync(CancellationToken cancellationToken)
    {
        if (_schemaReady)
            return;
        await _schemaGate.WaitAsync(cancellationToken);
        try
        {
            if (_schemaReady)
                return;
            await using var command = _dataSource!.CreateCommand(
                """
                CREATE EXTENSION IF NOT EXISTS vector;
                CREATE TABLE IF NOT EXISTS documents (
                    id              uuid PRIMARY KEY,
                    "chronicleId"   text,
                    "contributorId" text,
                    topic           text,
                    "createdAt"     timestamptz,
                    embedding       vector(1536),
                    metadata        jsonb
                )
                """);
            await command.ExecuteNonQueryAsync(cancellationToken);
            _schemaReady = true;
        }
        finally
        {
            _schemaGate.Release();
        }
    }
}
