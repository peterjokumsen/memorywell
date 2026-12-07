FROM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /src

COPY MemoryWell.Api.csproj ./
RUN dotnet restore MemoryWell.Api.csproj

COPY . ./
RUN dotnet publish MemoryWell.Api.csproj \
    --configuration Release \
    --no-restore \
    --output /app/publish \
    /p:UseAppHost=false

FROM mcr.microsoft.com/dotnet/aspnet:10.0 AS runtime
WORKDIR /app
ENV ASPNETCORE_URLS=http://+:8000 \
    ASPNETCORE_HTTP_PORTS=8000
EXPOSE 8000
COPY --from=build /app/publish ./
USER $APP_UID
ENTRYPOINT ["dotnet", "MemoryWell.Api.dll"]
