using MemoryWell.Bff.Services;
using MemoryWell.Core.Persistence;
using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Bff.Tests;

public sealed class CosmosEntityStoreConfigTests
{
    [Fact]
    public void ReadsManagedIdentitySettingsFromNormalizedEnvironmentVariableKeys()
    {
        var prefix = $"MW_BFF_TEST_{Guid.NewGuid():N}_";
        Environment.SetEnvironmentVariable(
            prefix + "CosmosDBConnection__accountEndpoint",
            "https://example.documents.azure.com:443/"
        );
        Environment.SetEnvironmentVariable(
            prefix + "CosmosDBConnection__clientId",
            "00000000-0000-0000-0000-000000000001"
        );

        try
        {
            var configuration = new ConfigurationBuilder().AddEnvironmentVariables(prefix).Build();

            using var store = new CosmosEntityStore(configuration);

            Assert.True(store.IsConfigured);
        }
        finally
        {
            Environment.SetEnvironmentVariable(
                prefix + "CosmosDBConnection__accountEndpoint",
                null
            );
            Environment.SetEnvironmentVariable(prefix + "CosmosDBConnection__clientId", null);
        }
    }

    [Fact]
    public void UsesLocalCosmosEndpointSetting()
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(
                new Dictionary<string, string?> { ["COSMOS_ENDPOINT"] = "https://localhost:8081" }
            )
            .Build();

        using var store = new CosmosEntityStore(configuration);

        Assert.True(store.IsConfigured);
    }

    [Fact]
    public void StaysUnconfiguredWhenEndpointIsMissing()
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(new Dictionary<string, string?>())
            .Build();

        using var store = new CosmosEntityStore(configuration);

        Assert.False(store.IsConfigured);
    }

    [Fact]
    public void LocalEmulatorUsesGatewayModeWithDefaultCertificateValidation()
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(
                new Dictionary<string, string?> { ["COSMOS_ENDPOINT"] = "https://localhost:8081" }
            )
            .Build();

        var options = CosmosConfiguration.CreateClientOptions(configuration);

        Assert.Equal(ConnectionMode.Gateway, options.ConnectionMode);
        Assert.Null(options.HttpClientFactory);
    }

    [Fact]
    public void LegacySslBypassSettingDoesNotInstallAnInsecureHandler()
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(
                new Dictionary<string, string?>
                {
                    ["COSMOS_ENDPOINT"] = "https://localhost:8081",
                    ["COSMOS_DISABLE_SSL_VERIFY"] = "1",
                }
            )
            .Build();

        var options = CosmosConfiguration.CreateClientOptions(configuration);

        Assert.Null(options.HttpClientFactory);
    }

    [Fact]
    public void CloudEndpointKeepsDefaultClientAndCertificateHandling()
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(
                new Dictionary<string, string?>
                {
                    ["COSMOS_ENDPOINT"] = "https://example.documents.azure.com:443/",
                }
            )
            .Build();

        var options = CosmosConfiguration.CreateClientOptions(configuration);
        var defaults = new CosmosClientOptions();

        Assert.Equal(defaults.ConnectionMode, options.ConnectionMode);
        Assert.Equal(defaults.HttpClientFactory, options.HttpClientFactory);
    }
}
