using System.Security.Cryptography;
using System.Text;
using Datum.SolidWorksWorker;

var builder = WebApplication.CreateBuilder(args);

string workRoot = Environment.GetEnvironmentVariable("DATUM_WORK_ROOT") ?? @"C:\datum";
string tokenFile = Path.Combine(workRoot, "worker_token.txt");
string expectedToken = Environment.GetEnvironmentVariable("DATUM_WORKER_TOKEN")
    ?? (File.Exists(tokenFile) ? File.ReadAllText(tokenFile).Trim() : "");

builder.Services.AddSingleton<StaDispatcher>();
builder.Services.AddSingleton(_ => new SolidWorksBridge(workRoot));

var app = builder.Build();

app.Use(async (ctx, next) =>
{
    if (ctx.Request.Path == "/health")
    {
        await next();
        return;
    }
    if (string.IsNullOrEmpty(expectedToken))
    {
        ctx.Response.StatusCode = 503;
        await ctx.Response.WriteAsJsonAsync(new { error = "worker_token_not_configured" });
        return;
    }
    string provided = ctx.Request.Headers["X-Datum-Token"].ToString();
    byte[] a = Encoding.UTF8.GetBytes(provided);
    byte[] b = Encoding.UTF8.GetBytes(expectedToken);
    if (a.Length != b.Length || !CryptographicOperations.FixedTimeEquals(a, b))
    {
        ctx.Response.StatusCode = 401;
        await ctx.Response.WriteAsJsonAsync(new { error = "unauthorized" });
        return;
    }
    await next();
});

app.MapGet("/health", () => Results.Ok(new
{
    ok = true,
    service = "datum-solidworks-worker",
    sessionId = System.Diagnostics.Process.GetCurrentProcess().SessionId
}));

app.MapGet("/api/v1/status", async (StaDispatcher sta, SolidWorksBridge sw, CancellationToken ct) =>
    Results.Ok(await sta.InvokeAsync(sw.GetStatus, ct)));

app.MapPost("/api/v1/inspect", async (InspectRequest req, StaDispatcher sta, SolidWorksBridge sw, CancellationToken ct) =>
{
    try
    {
        var resp = await sta.InvokeAsync(() => sw.InspectDocument(req.DocumentPath), ct);
        return Results.Ok(resp);
    }
    catch (Exception ex)
    {
        return Results.BadRequest(new { error = ex.Message });
    }
});

app.MapPost("/api/v1/apply", async (ApplyChangesRequest req, StaDispatcher sta, SolidWorksBridge sw, CancellationToken ct) =>
{
    var resp = await sta.InvokeAsync(() => sw.ApplyChanges(req), ct);
    return Results.Ok(resp);
});

app.MapPost("/api/v1/generate-fixture", async (GenerateFixtureRequest req, StaDispatcher sta, SolidWorksBridge sw, CancellationToken ct) =>
{
    var resp = await sta.InvokeAsync(() => sw.GenerateParametricFixture(req), ct);
    return Results.Ok(resp);
});

app.MapGet("/api/v1/artifact", (string path) =>
{
    string fullWork = Path.GetFullPath(workRoot);
    string fullTarget = Path.GetFullPath(path);
    if (!fullTarget.StartsWith(fullWork, StringComparison.OrdinalIgnoreCase) || !File.Exists(fullTarget))
    {
        return Results.NotFound(new { error = "artifact_not_found_or_out_of_scope" });
    }
    return Results.File(fullTarget, "application/octet-stream", Path.GetFileName(fullTarget));
});

string bindUrl = Environment.GetEnvironmentVariable("DATUM_WORKER_URL") ?? "http://0.0.0.0:7700";
app.Run(bindUrl);
