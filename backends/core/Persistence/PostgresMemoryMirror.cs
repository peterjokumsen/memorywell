using MemoryWell.Core.Agents;
using Microsoft.Extensions.Configuration;
using Npgsql;
using NpgsqlTypes;

namespace MemoryWell.Core.Persistence;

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
    private volatile bool _schemaReady;

    public PostgresMemoryMirror(IConfiguration configuration)
    {
        var connectionString = configuration["POSTGRES_CONNECTION_STRING"];
        if (!string.IsNullOrWhiteSpace(connectionString))
            _dataSource = NpgsqlDataSource.Create(
                PostgresConnectionString.Normalize(connectionString)
            );
    }

    public bool IsConfigured => _dataSource is not null;

    public async Task UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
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

        var metadata = System.Text.Json.JsonSerializer.Serialize(
            new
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
                is_private = memory.IsPrivate,
            }
        );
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
                """
            );
            await command.ExecuteNonQueryAsync(cancellationToken);
            _schemaReady = true;
        }
        finally
        {
            _schemaGate.Release();
        }
    }
}
