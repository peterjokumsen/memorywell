using Npgsql;

namespace MemoryWell.Core.Persistence;

public static class PostgresConnectionString
{
    /// <summary>
    /// Bicep outputs the Postgres secret as a <c>postgresql://</c> URI (shared
    /// with the Python-era tooling). Npgsql requires keyword/value form, so
    /// convert URI credentials before creating the data source.
    /// </summary>
    public static string Normalize(string connectionString)
    {
        if (
            !connectionString.StartsWith("postgres://", StringComparison.OrdinalIgnoreCase)
            && !connectionString.StartsWith("postgresql://", StringComparison.OrdinalIgnoreCase)
        )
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
            SslMode = ParseSslMode(uri.Query),
        };
        return builder.ConnectionString;
    }

    private static SslMode ParseSslMode(string query)
    {
        foreach (var pair in query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var parts = pair.Split('=', 2);
            if (
                !parts[0].Equals("sslmode", StringComparison.OrdinalIgnoreCase)
                || parts.Length != 2
            )
                continue;
            return Uri.UnescapeDataString(parts[1]).ToLowerInvariant() switch
            {
                "disable" => SslMode.Disable,
                "allow" => SslMode.Allow,
                "prefer" => SslMode.Prefer,
                "require" => SslMode.Require,
                "verify-ca" => SslMode.VerifyCA,
                "verify-full" => SslMode.VerifyFull,
                _ => SslMode.Require,
            };
        }

        return SslMode.Require;
    }
}
