namespace Datum.SolidWorksWorker;

public sealed record WorkerStatusResponse(
    bool Connected,
    string RevisionNumber,
    int ProcessId,
    int SessionId,
    bool IsInteractiveSession,
    string MachineName,
    string WorkRoot
);

public sealed record ParameterInfo(
    string FullName,
    string Name,
    string FeatureName,
    string ComponentName,
    double ValueMmOrDeg,
    string Unit,
    bool IsDriven
);

public sealed record FeatureInfo(
    string Name,
    string TypeName,
    bool Suppressed,
    int ErrorCode
);

public sealed record MateInfo(
    string Name,
    int MateType,
    int Alignment,
    double MaxVariation,
    double MinVariation
);

public sealed record InterferenceRecord(
    string ComponentA,
    string ComponentB,
    double VolumeMm3
);

public sealed record BoundingBoxInfo(
    double MinXMm, double MinYMm, double MinZMm,
    double MaxXMm, double MaxYMm, double MaxZMm,
    double SizeXMm, double SizeYMm, double SizeZMm
);

public sealed record MassPropertiesInfo(
    double VolumeMm3,
    double SurfaceAreaMm2,
    double MassKg,
    double[] CenterOfMassMm
);

public sealed record InspectRequest(string DocumentPath);

public sealed record InspectResponse(
    string DocumentPath,
    string DocumentType,
    string Title,
    List<string> Components,
    List<FeatureInfo> Features,
    List<ParameterInfo> Parameters,
    List<MateInfo> Mates,
    BoundingBoxInfo? BoundingBox,
    MassPropertiesInfo? MassProperties,
    List<InterferenceRecord> Interferences,
    List<string> RebuildErrors,
    double ElapsedMs
);

public sealed record ParameterEdit(
    string ParameterName,
    double TargetValue,
    string Unit = "mm"
);

public sealed record ApplyChangesRequest(
    string SourceDocumentPath,
    string RevisionId,
    List<ParameterEdit> Edits,
    bool ExportStep = true,
    bool ExportStl = true,
    bool CheckInterference = true
);

public sealed record ApplyChangesResponse(
    bool Success,
    string RevisionId,
    string WorkingDocumentPath,
    string? StepPath,
    string? StlPath,
    bool RebuildSucceeded,
    List<string> RebuildErrors,
    Dictionary<string, double> BeforeValues,
    Dictionary<string, double> AfterValues,
    BoundingBoxInfo? BoundingBox,
    MassPropertiesInfo? MassProperties,
    List<InterferenceRecord> Interferences,
    string? Error,
    double ElapsedMs
);

public sealed record GenerateFixtureRequest(
    string FixtureName,
    string OutputDir,
    double PlateWidthMm = 120.0,
    double PlateLengthMm = 80.0,
    double PlateThicknessMm = 12.0,
    double HoleSpacingMm = 60.0,
    double HoleDiameterMm = 10.0,
    double BossHeightMm = 20.0,
    double BossDiameterMm = 26.0,
    double MountClearanceMm = 4.0
);

public sealed record GenerateFixtureResponse(
    bool Success,
    string AssemblyPath,
    List<string> PartPaths,
    List<ParameterInfo> Parameters,
    string? StepPath,
    string? StlPath,
    string? Error,
    double ElapsedMs
);
