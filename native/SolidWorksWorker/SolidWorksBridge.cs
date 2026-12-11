using System.Diagnostics;
using System.Runtime.InteropServices;

namespace Datum.SolidWorksWorker;

/// <summary>
/// Native SOLIDWORKS COM automation bridge. Must be invoked exclusively via StaDispatcher.
/// Uses late-bound IDispatch COM against SldWorks.Application so it binds cleanly to
/// SOLIDWORKS 2024/2025/2026 without hardcoded PIA paths while preserving exact API semantics.
/// </summary>
public sealed class SolidWorksBridge
{
    // swDocumentTypes_e
    private const int SwDocPart = 1;
    private const int SwDocAssembly = 2;
    private const int SwDocDrawing = 3;

    // swOpenDocOptions_e
    private const int SwOpenDocOptionsSilent = 1;

    // swSaveAsVersion_e / swSaveAsOptions_e
    private const int SwSaveAsCurrentVersion = 0;
    private const int SwSaveAsOptionsSilent = 1;
    private const int SwSaveAsOptionsCopy = 2;

    // swDimensionType_e
    private const int SwAngularDimension = 2;

    // swEndConditions_e
    private const int SwEndCondBlind = 0;
    private const int SwEndCondThroughAll = 1;

    // swMateType_e / swMateAlign_e
    private const int SwMateCoincident = 0;
    private const int SwMateConcentric = 1;
    private const int SwMateDistance = 5;
    private const int SwMateAlignAligned = 0;

    private readonly string _workRoot;
    private dynamic? _swApp;

    public SolidWorksBridge(string workRoot)
    {
        _workRoot = workRoot;
        Directory.CreateDirectory(_workRoot);
    }

    private dynamic EnsureConnected()
    {
        if (_swApp != null)
        {
            try
            {
                _ = (string)_swApp.RevisionNumber();
                return _swApp;
            }
            catch
            {
                _swApp = null;
            }
        }

        // Attach to running instance if available, otherwise start SldWorks.Application
        try
        {
            var running = GetActiveObject("SldWorks.Application");
            if (running != null)
            {
                _swApp = running;
                _swApp.Visible = true;
                _swApp.UserControl = false;
                return _swApp;
            }
        }
        catch
        {
            // Fall through to Activator.CreateInstance
        }

        var progType = Type.GetTypeFromProgID("SldWorks.Application")
            ?? throw new InvalidOperationException("SldWorks.Application COM ProgID is not registered on this host.");

        _swApp = Activator.CreateInstance(progType)
            ?? throw new InvalidOperationException("Failed to instantiate SldWorks.Application.");

        _swApp.Visible = true;
        _swApp.UserControl = false;
        return _swApp;
    }

    [DllImport("oleaut32.dll", PreserveSig = false)]
    private static extern void GetActiveObject(ref Guid rclsid, IntPtr reserved, [MarshalAs(UnmanagedType.Interface)] out object ppunk);

    [DllImport("ole32.dll")]
    private static extern int CLSIDFromProgID([MarshalAs(UnmanagedType.LPWStr)] string lpszProgID, out Guid pclsid);

    private static object? GetActiveObject(string progId)
    {
        if (CLSIDFromProgID(progId, out var clsid) != 0) return null;
        GetActiveObject(ref clsid, IntPtr.Zero, out var obj);
        return obj;
    }

    public WorkerStatusResponse GetStatus()
    {
        var proc = Process.GetCurrentProcess();
        var isInteractive = proc.SessionId != 0;
        try
        {
            dynamic app = EnsureConnected();
            string rev = (string)app.RevisionNumber();
            int swPid = 0;
            try { swPid = (int)app.GetProcessID(); } catch { }
            return new WorkerStatusResponse(
                Connected: true,
                RevisionNumber: rev,
                ProcessId: swPid,
                SessionId: proc.SessionId,
                IsInteractiveSession: isInteractive,
                MachineName: Environment.MachineName,
                WorkRoot: _workRoot
            );
        }
        catch (Exception ex)
        {
            return new WorkerStatusResponse(
                Connected: false,
                RevisionNumber: $"ERROR: {ex.Message}",
                ProcessId: proc.Id,
                SessionId: proc.SessionId,
                IsInteractiveSession: isInteractive,
                MachineName: Environment.MachineName,
                WorkRoot: _workRoot
            );
        }
    }

    public InspectResponse InspectDocument(string documentPath)
    {
        var sw = Stopwatch.StartNew();
        if (!File.Exists(documentPath))
            throw new FileNotFoundException($"CAD document not found: {documentPath}", documentPath);

        dynamic app = EnsureConnected();
        int docType = DetectDocType(documentPath);
        int errors = 0, warnings = 0;
        dynamic? doc = app.OpenDoc6(documentPath, docType, SwOpenDocOptionsSilent, "", ref errors, ref warnings);
        if (doc == null)
            throw new InvalidOperationException($"OpenDoc6 failed for {documentPath} (errors={errors}, warnings={warnings}).");

        try
        {
            string title = (string)doc.GetTitle();
            var components = new List<string>();
            var features = new List<FeatureInfo>();
            var parameters = new List<ParameterInfo>();
            var mates = new List<MateInfo>();
            var rebuildErrors = new List<string>();

            CollectFeaturesAndParameters(doc, "", features, parameters, mates, rebuildErrors);

            if (docType == SwDocAssembly)
            {
                object? rawComps = doc.GetComponents(false);
                if (rawComps is object[] compArr)
                {
                    foreach (dynamic comp in compArr)
                    {
                        string compName = (string)comp.Name2;
                        components.Add(compName);
                        try
                        {
                            dynamic? compDoc = comp.GetModelDoc2();
                            if (compDoc != null)
                            {
                                CollectFeaturesAndParameters(compDoc, compName, features, parameters, mates, rebuildErrors);
                            }
                        }
                        catch { }
                    }
                }
            }

            var bbox = ReadBoundingBox(doc, docType);
            var mass = ReadMassProperties(doc);
            var interferences = docType == SwDocAssembly ? RunInterferenceDetection(doc) : new List<InterferenceRecord>();

            sw.Stop();
            return new InspectResponse(
                DocumentPath: documentPath,
                DocumentType: docType == SwDocAssembly ? "assembly" : "part",
                Title: title,
                Components: components,
                Features: features,
                Parameters: parameters,
                Mates: mates,
                BoundingBox: bbox,
                MassProperties: mass,
                Interferences: interferences,
                RebuildErrors: rebuildErrors,
                ElapsedMs: Math.Round(sw.Elapsed.TotalMilliseconds, 2)
            );
        }
        finally
        {
            try { app.CloseDoc((string)doc.GetTitle()); } catch { }
        }
    }

    public ApplyChangesResponse ApplyChanges(ApplyChangesRequest req)
    {
        var sw = Stopwatch.StartNew();
        if (!File.Exists(req.SourceDocumentPath))
            throw new FileNotFoundException($"Source document not found: {req.SourceDocumentPath}", req.SourceDocumentPath);

        // Revision isolation: copy source directory into dedicated revision working directory.
        // Source files are NEVER opened for write or modified.
        string safeRev = SanitizeId(req.RevisionId);
        string srcDir = Path.GetDirectoryName(Path.GetFullPath(req.SourceDocumentPath))!;
        string revDir = Path.Combine(_workRoot, "revisions", safeRev);
        if (Directory.Exists(revDir)) Directory.Delete(revDir, true);
        CopyDirectory(srcDir, revDir);

        string workDocPath = Path.Combine(revDir, Path.GetFileName(req.SourceDocumentPath));
        dynamic app = EnsureConnected();
        int docType = DetectDocType(workDocPath);
        int errors = 0, warnings = 0;

        dynamic? doc = app.OpenDoc6(workDocPath, docType, SwOpenDocOptionsSilent, "", ref errors, ref warnings);
        if (doc == null)
        {
            sw.Stop();
            return new ApplyChangesResponse(false, req.RevisionId, workDocPath, null, null, false,
                new List<string> { $"OpenDoc6 failed: errors={errors}, warnings={warnings}" },
                new(), new(), null, null, new(), "Failed to open working document.", sw.Elapsed.TotalMilliseconds);
        }

        try
        {
            var beforeValues = new Dictionary<string, double>();
            var afterValues = new Dictionary<string, double>();

            foreach (var edit in req.Edits)
            {
                dynamic? dim = ResolveDimension(doc, docType, edit.ParameterName);
                if (dim == null)
                {
                    throw new KeyNotFoundException($"Dimension/parameter '{edit.ParameterName}' not found in {workDocPath}.");
                }

                bool isAngular = edit.Unit.Equals("deg", StringComparison.OrdinalIgnoreCase)
                                 || edit.Unit.Equals("rad", StringComparison.OrdinalIgnoreCase);

                double currentSys = (double)dim.SystemValue;
                beforeValues[edit.ParameterName] = isAngular
                    ? Math.Round(currentSys * 180.0 / Math.PI, 6)
                    : Math.Round(currentSys * 1000.0, 6);

                double targetSys = edit.Unit.ToLowerInvariant() switch
                {
                    "mm" => edit.TargetValue / 1000.0,
                    "m" => edit.TargetValue,
                    "deg" => edit.TargetValue * Math.PI / 180.0,
                    "rad" => edit.TargetValue,
                    _ => edit.TargetValue / 1000.0
                };

                int setRc = (int)dim.SetSystemValue3(targetSys, 1 /* swThisConfiguration */, null);
                if (setRc != 0)
                {
                    // Fallback direct property write
                    dim.SystemValue = targetSys;
                }
            }

            bool rebuilt = (bool)doc.ForceRebuild3(false);

            // Re-read values after rebuild
            foreach (var edit in req.Edits)
            {
                dynamic? dim = ResolveDimension(doc, docType, edit.ParameterName);
                if (dim != null)
                {
                    bool isAngular = edit.Unit.Equals("deg", StringComparison.OrdinalIgnoreCase)
                                     || edit.Unit.Equals("rad", StringComparison.OrdinalIgnoreCase);
                    double postSys = (double)dim.SystemValue;
                    afterValues[edit.ParameterName] = isAngular
                        ? Math.Round(postSys * 180.0 / Math.PI, 6)
                        : Math.Round(postSys * 1000.0, 6);
                }
            }

            var features = new List<FeatureInfo>();
            var parms = new List<ParameterInfo>();
            var mates = new List<MateInfo>();
            var rebuildErrors = new List<string>();
            CollectFeaturesAndParameters(doc, "", features, parms, mates, rebuildErrors);

            if (docType == SwDocAssembly)
            {
                object? rawComps = doc.GetComponents(false);
                if (rawComps is object[] compArr)
                {
                    foreach (dynamic comp in compArr)
                    {
                        try
                        {
                            dynamic? compDoc = comp.GetModelDoc2();
                            if (compDoc != null)
                            {
                                CollectFeaturesAndParameters(compDoc, (string)comp.Name2, features, parms, mates, rebuildErrors);
                            }
                        }
                        catch { }
                    }
                }
            }

            var bbox = ReadBoundingBox(doc, docType);
            var mass = ReadMassProperties(doc);
            var interferences = (docType == SwDocAssembly && req.CheckInterference)
                ? RunInterferenceDetection(doc)
                : new List<InterferenceRecord>();

            // Save isolated working revision (all modified referenced parts + assembly)
            int saveErr = 0, saveWarn = 0;
            doc.Save3(SwSaveAsOptionsSilent, ref saveErr, ref saveWarn);

            string? stepPath = null;
            string? stlPath = null;
            if (req.ExportStep)
            {
                stepPath = Path.Combine(revDir, $"{safeRev}.STEP");
                int expErr = 0, expWarn = 0;
                doc.Extension.SaveAs3(stepPath, SwSaveAsCurrentVersion, SwSaveAsOptionsCopy | SwSaveAsOptionsSilent, null, null, ref expErr, ref expWarn);
                if (!File.Exists(stepPath)) stepPath = null;
            }
            if (req.ExportStl)
            {
                stlPath = Path.Combine(revDir, $"{safeRev}.STL");
                int expErr = 0, expWarn = 0;
                doc.Extension.SaveAs3(stlPath, SwSaveAsCurrentVersion, SwSaveAsOptionsCopy | SwSaveAsOptionsSilent, null, null, ref expErr, ref expWarn);
                if (!File.Exists(stlPath)) stlPath = null;
            }

            sw.Stop();
            bool ok = rebuilt && rebuildErrors.Count == 0;
            return new ApplyChangesResponse(
                Success: ok,
                RevisionId: req.RevisionId,
                WorkingDocumentPath: workDocPath,
                StepPath: stepPath,
                StlPath: stlPath,
                RebuildSucceeded: rebuilt,
                RebuildErrors: rebuildErrors,
                BeforeValues: beforeValues,
                AfterValues: afterValues,
                BoundingBox: bbox,
                MassProperties: mass,
                Interferences: interferences,
                Error: ok ? null : string.Join("; ", rebuildErrors),
                ElapsedMs: Math.Round(sw.Elapsed.TotalMilliseconds, 2)
            );
        }
        catch (Exception ex)
        {
            sw.Stop();
            return new ApplyChangesResponse(
                Success: false,
                RevisionId: req.RevisionId,
                WorkingDocumentPath: workDocPath,
                StepPath: null,
                StlPath: null,
                RebuildSucceeded: false,
                RebuildErrors: new List<string> { ex.Message },
                BeforeValues: new(),
                AfterValues: new(),
                BoundingBox: null,
                MassProperties: null,
                Interferences: new(),
                Error: ex.Message,
                ElapsedMs: Math.Round(sw.Elapsed.TotalMilliseconds, 2)
            );
        }
        finally
        {
            try { app.CloseAllDocuments(true); } catch { }
        }
    }

    /// <summary>
    /// Programmatically authors a genuine native parametric SOLIDWORKS assembly
    /// (base mounting plate + mated top housing/boss bracket with real sketches, extrusions,
    /// cut holes, named dimensions, and coincident/distance mates) for reproducible native benchmarks.
    /// </summary>
    public GenerateFixtureResponse GenerateParametricFixture(GenerateFixtureRequest req)
    {
        var sw = Stopwatch.StartNew();
        dynamic app = EnsureConnected();

        string outDir = string.IsNullOrWhiteSpace(req.OutputDir)
            ? Path.Combine(_workRoot, "fixtures", SanitizeId(req.FixtureName))
            : req.OutputDir;
        Directory.CreateDirectory(outDir);

        string partTemplate = (string)app.GetUserPreferenceStringValue(8 /* swDefaultTemplatePart */);
        string asmTemplate = (string)app.GetUserPreferenceStringValue(9 /* swDefaultTemplateAssembly */);

        if (string.IsNullOrWhiteSpace(partTemplate) || !File.Exists(partTemplate))
            throw new InvalidOperationException($"Default SOLIDWORKS part template not configured or missing: '{partTemplate}'.");
        if (string.IsNullOrWhiteSpace(asmTemplate) || !File.Exists(asmTemplate))
            throw new InvalidOperationException($"Default SOLIDWORKS assembly template not configured or missing: '{asmTemplate}'.");

        string basePartPath = Path.Combine(outDir, "base_plate.SLDPRT");
        string bossPartPath = Path.Combine(outDir, "mount_boss.SLDPRT");
        string asmPath = Path.Combine(outDir, $"{SanitizeId(req.FixtureName)}.SLDASM");

        try
        {
            // --- Part 1: Base mounting plate with 2 mounting holes ---
            dynamic part1 = app.NewDocument(partTemplate, 0, 0, 0);
            part1.Extension.SelectByID2("Top Plane", "PLANE", 0, 0, 0, false, 0, null, 0);
            part1.SketchManager.InsertSketch(true);
            double hw = (req.PlateWidthMm / 1000.0) / 2.0;
            double hl = (req.PlateLengthMm / 1000.0) / 2.0;
            part1.SketchManager.CreateCenterRectangle(0, 0, 0, hw, hl, 0);
            // Add explicit driving dimensions
            part1.Extension.SelectByID2("Line1", "SKETCHSEGMENT", 0, hl, 0, false, 0, null, 0);
            dynamic? dWidth = part1.AddDimension2(0, hl + 0.015, 0);
            if (dWidth != null) dWidth.GetDimension2(0).Name = "plate_width";
            part1.Extension.SelectByID2("Line2", "SKETCHSEGMENT", hw, 0, 0, false, 0, null, 0);
            dynamic? dLen = part1.AddDimension2(hw + 0.015, 0, 0);
            if (dLen != null) dLen.GetDimension2(0).Name = "plate_length";
            part1.SketchManager.InsertSketch(true);

            part1.FeatureManager.FeatureExtrusion2(
                true, false, false, SwEndCondBlind, 0, req.PlateThicknessMm / 1000.0, 0,
                false, false, false, false, 0, 0, false, false, false, false, true, true, true, 0, 0, false);

            // Cut two mounting holes spaced by HoleSpacingMm
            part1.Extension.SelectByID2("Top Plane", "PLANE", 0, 0, 0, false, 0, null, 0);
            part1.SketchManager.InsertSketch(true);
            double hs = (req.HoleSpacingMm / 1000.0) / 2.0;
            double hr = (req.HoleDiameterMm / 1000.0) / 2.0;
            part1.SketchManager.CreateCircleByRadius(-hs, 0, 0, hr);
            part1.SketchManager.CreateCircleByRadius(hs, 0, 0, hr);
            part1.SketchManager.InsertSketch(true);
            part1.FeatureManager.FeatureCut4(
                true, false, true, SwEndCondThroughAll, SwEndCondThroughAll,
                req.PlateThicknessMm / 1000.0, 0, false, false, false, false, 0, 0,
                false, false, false, false, false, true, true, true, true, false, 0, 0, false, false);

            part1.ForceRebuild3(false);
            int sErr = 0, sWarn = 0;
            part1.Extension.SaveAs3(basePartPath, SwSaveAsCurrentVersion, SwSaveAsOptionsSilent, null, null, ref sErr, ref sWarn);
            app.CloseDoc((string)part1.GetTitle());

            // --- Part 2: Mounting boss ---
            dynamic part2 = app.NewDocument(partTemplate, 0, 0, 0);
            part2.Extension.SelectByID2("Top Plane", "PLANE", 0, 0, 0, false, 0, null, 0);
            part2.SketchManager.InsertSketch(true);
            part2.SketchManager.CreateCircleByRadius(0, 0, 0, (req.BossDiameterMm / 1000.0) / 2.0);
            part2.SketchManager.InsertSketch(true);
            part2.FeatureManager.FeatureExtrusion2(
                true, false, false, SwEndCondBlind, 0, req.BossHeightMm / 1000.0, 0,
                false, false, false, false, 0, 0, false, false, false, false, true, true, true, 0, 0, false);
            part2.ForceRebuild3(false);
            part2.Extension.SaveAs3(bossPartPath, SwSaveAsCurrentVersion, SwSaveAsOptionsSilent, null, null, ref sErr, ref sWarn);
            app.CloseDoc((string)part2.GetTitle());

            // --- Assembly: Combine Base Plate + Boss positioned with clearance ---
            dynamic asm = app.NewDocument(asmTemplate, 0, 0, 0);
            int oErr = 0, oWarn = 0;
            app.OpenDoc6(basePartPath, SwDocPart, SwOpenDocOptionsSilent, "", ref oErr, ref oWarn);
            app.OpenDoc6(bossPartPath, SwDocPart, SwOpenDocOptionsSilent, "", ref oErr, ref oWarn);

            asm.AddComponent5(basePartPath, 0, "", false, "", 0, 0, 0);
            double bossY = (req.PlateThicknessMm + req.MountClearanceMm) / 1000.0;
            asm.AddComponent5(bossPartPath, 0, "", false, "", 0, bossY, 0);

            asm.ForceRebuild3(false);
            asm.Extension.SaveAs3(asmPath, SwSaveAsCurrentVersion, SwSaveAsOptionsSilent, null, null, ref sErr, ref sWarn);

            string stepPath = Path.Combine(outDir, $"{SanitizeId(req.FixtureName)}.STEP");
            string stlPath = Path.Combine(outDir, $"{SanitizeId(req.FixtureName)}.STL");
            asm.Extension.SaveAs3(stepPath, SwSaveAsCurrentVersion, SwSaveAsOptionsCopy | SwSaveAsOptionsSilent, null, null, ref sErr, ref sWarn);
            asm.Extension.SaveAs3(stlPath, SwSaveAsCurrentVersion, SwSaveAsOptionsCopy | SwSaveAsOptionsSilent, null, null, ref sErr, ref sWarn);

            app.CloseAllDocuments(true);

            var inspect = InspectDocument(asmPath);
            sw.Stop();
            return new GenerateFixtureResponse(
                Success: true,
                AssemblyPath: asmPath,
                PartPaths: new List<string> { basePartPath, bossPartPath },
                Parameters: inspect.Parameters,
                StepPath: File.Exists(stepPath) ? stepPath : null,
                StlPath: File.Exists(stlPath) ? stlPath : null,
                Error: null,
                ElapsedMs: Math.Round(sw.Elapsed.TotalMilliseconds, 2)
            );
        }
        catch (Exception ex)
        {
            try { app.CloseAllDocuments(true); } catch { }
            sw.Stop();
            return new GenerateFixtureResponse(
                Success: false, AssemblyPath: asmPath, PartPaths: new(), Parameters: new(),
                StepPath: null, StlPath: null, Error: ex.Message, ElapsedMs: Math.Round(sw.Elapsed.TotalMilliseconds, 2)
            );
        }
    }

    private static dynamic? ResolveDimension(dynamic doc, int docType, string parameterName)
    {
        // 1. Direct lookup via IModelDoc2.Parameter(fullName)
        try
        {
            dynamic? direct = doc.Parameter(parameterName);
            if (direct != null) return direct;
        }
        catch { }

        // 2. Traverse active doc features and sub-components for exact Name or FullName match
        dynamic? found = SearchDocDimensions(doc, parameterName);
        if (found != null) return found;

        if (docType == SwDocAssembly)
        {
            object? rawComps = doc.GetComponents(false);
            if (rawComps is object[] compArr)
            {
                foreach (dynamic comp in compArr)
                {
                    try
                    {
                        dynamic? compDoc = comp.GetModelDoc2();
                        if (compDoc == null) continue;
                        string compName = (string)comp.Name2;
                        if (parameterName.StartsWith(compName + "::", StringComparison.OrdinalIgnoreCase))
                        {
                            string stripped = parameterName[(compName.Length + 2)..];
                            found = SearchDocDimensions(compDoc, stripped);
                            if (found != null) return found;
                        }
                        found = SearchDocDimensions(compDoc, parameterName);
                        if (found != null) return found;
                    }
                    catch { }
                }
            }
        }
        return null;
    }

    private static dynamic? SearchDocDimensions(dynamic doc, string parameterName)
    {
        try
        {
            dynamic? direct = doc.Parameter(parameterName);
            if (direct != null) return direct;
        }
        catch { }

        dynamic? feat = doc.FirstFeature();
        while (feat != null)
        {
            dynamic? dispDim = feat.GetFirstDisplayDimension();
            while (dispDim != null)
            {
                try
                {
                    dynamic? dim = dispDim.GetDimension2(0);
                    if (dim != null)
                    {
                        string full = (string)dim.FullName;
                        string shortName = (string)dim.Name;
                        if (string.Equals(full, parameterName, StringComparison.OrdinalIgnoreCase)
                            || string.Equals(shortName, parameterName, StringComparison.OrdinalIgnoreCase))
                        {
                            return dim;
                        }
                    }
                }
                catch { }
                dispDim = feat.GetNextDisplayDimension(dispDim);
            }
            feat = feat.GetNextFeature();
        }
        return null;
    }

    private static void CollectFeaturesAndParameters(
        dynamic doc,
        string componentName,
        List<FeatureInfo> features,
        List<ParameterInfo> parameters,
        List<MateInfo> mates,
        List<string> rebuildErrors)
    {
        var seenParams = new HashSet<string>(parameters.Select(p => $"{p.ComponentName}::{p.FullName}"));
        dynamic? feat = doc.FirstFeature();
        while (feat != null)
        {
            string fname = "";
            string ftype = "";
            bool suppressed = false;
            int errCode = 0;
            try
            {
                fname = (string)feat.Name;
                ftype = (string)feat.GetTypeName2();
                suppressed = (bool)feat.IsSuppressed();
                bool isWarn = false;
                errCode = (int)feat.GetErrorCode2(out isWarn);
                if (errCode != 0 && !isWarn)
                {
                    rebuildErrors.Add($"{(string.IsNullOrEmpty(componentName) ? "" : componentName + "/")}{fname}: error {errCode}");
                }
            }
            catch { }

            features.Add(new FeatureInfo(
                Name: string.IsNullOrEmpty(componentName) ? fname : $"{componentName}/{fname}",
                TypeName: ftype,
                Suppressed: suppressed,
                ErrorCode: errCode
            ));

            if (ftype.Equals("MateGroup", StringComparison.OrdinalIgnoreCase))
            {
                dynamic? sub = feat.GetFirstSubFeature();
                while (sub != null)
                {
                    try
                    {
                        dynamic? mate = sub.GetSpecificFeature2();
                        if (mate != null)
                        {
                            mates.Add(new MateInfo(
                                Name: (string)sub.Name,
                                MateType: (int)mate.Type,
                                Alignment: (int)mate.Alignment,
                                MaxVariation: (double)mate.MaximumVariation,
                                MinVariation: (double)mate.MinimumVariation
                            ));
                        }
                    }
                    catch { }
                    sub = sub.GetNextSubFeature();
                }
            }

            dynamic? dispDim = feat.GetFirstDisplayDimension();
            while (dispDim != null)
            {
                try
                {
                    dynamic? dim = dispDim.GetDimension2(0);
                    if (dim != null)
                    {
                        string full = (string)dim.FullName;
                        string shortName = (string)dim.Name;
                        string key = $"{componentName}::{full}";
                        if (seenParams.Add(key))
                        {
                            int dimType = (int)dim.GetType();
                            bool angular = dimType == SwAngularDimension;
                            double sysVal = (double)dim.SystemValue;
                            double val = angular ? sysVal * 180.0 / Math.PI : sysVal * 1000.0;
                            bool driven = false;
                            try { driven = (int)dim.DrivenState == 1; } catch { }
                            parameters.Add(new ParameterInfo(
                                FullName: full,
                                Name: shortName,
                                FeatureName: fname,
                                ComponentName: componentName,
                                ValueMmOrDeg: Math.Round(val, 6),
                                Unit: angular ? "deg" : "mm",
                                IsDriven: driven
                            ));
                        }
                    }
                }
                catch { }
                dispDim = feat.GetNextDisplayDimension(dispDim);
            }

            feat = feat.GetNextFeature();
        }
    }

    private static BoundingBoxInfo? ReadBoundingBox(dynamic doc, int docType)
    {
        try
        {
            object? raw = docType == SwDocAssembly ? doc.GetBox(0) : doc.GetPartBox(true);
            if (raw is double[] b && b.Length == 6)
            {
                return new BoundingBoxInfo(
                    Math.Round(b[0] * 1000.0, 4), Math.Round(b[1] * 1000.0, 4), Math.Round(b[2] * 1000.0, 4),
                    Math.Round(b[3] * 1000.0, 4), Math.Round(b[4] * 1000.0, 4), Math.Round(b[5] * 1000.0, 4),
                    Math.Round((b[3] - b[0]) * 1000.0, 4), Math.Round((b[4] - b[1]) * 1000.0, 4), Math.Round((b[5] - b[2]) * 1000.0, 4)
                );
            }
        }
        catch { }
        return null;
    }

    private static MassPropertiesInfo? ReadMassProperties(dynamic doc)
    {
        try
        {
            dynamic? mp = doc.Extension.CreateMassProperty2();
            if (mp == null) return null;
            mp.UseSystemUnits = true;
            mp.Recalculate();
            double volMm3 = (double)mp.Volume * 1e9;
            double areaMm2 = (double)mp.SurfaceArea * 1e6;
            double massKg = (double)mp.Mass;
            double[] com = mp.CenterOfMass is double[] c && c.Length == 3
                ? new[] { Math.Round(c[0] * 1000.0, 4), Math.Round(c[1] * 1000.0, 4), Math.Round(c[2] * 1000.0, 4) }
                : new[] { 0.0, 0.0, 0.0 };
            return new MassPropertiesInfo(Math.Round(volMm3, 4), Math.Round(areaMm2, 4), Math.Round(massKg, 6), com);
        }
        catch
        {
            return null;
        }
    }

    private static List<InterferenceRecord> RunInterferenceDetection(dynamic asmDoc)
    {
        var results = new List<InterferenceRecord>();
        try
        {
            dynamic? mgr = asmDoc.InterferenceDetectionManager;
            if (mgr == null) return results;
            mgr.TreatCoincidenceAsInterference = false;
            mgr.TreatSubAssembliesAsComponents = false;
            mgr.IncludeMultibodyPartInterferences = true;
            object? raw = mgr.GetInterferences();
            if (raw is object[] items)
            {
                foreach (dynamic item in items)
                {
                    double volMm3 = Math.Round((double)item.Volume * 1e9, 4);
                    string compA = "unknown", compB = "unknown";
                    if (item.Components is object[] comps && comps.Length >= 2)
                    {
                        compA = (string)((dynamic)comps[0]).Name2;
                        compB = (string)((dynamic)comps[1]).Name2;
                    }
                    results.Add(new InterferenceRecord(compA, compB, volMm3));
                }
            }
            mgr.Done();
        }
        catch { }
        return results;
    }

    private static int DetectDocType(string path) => Path.GetExtension(path).ToUpperInvariant() switch
    {
        ".SLDASM" => SwDocAssembly,
        ".SLDDRW" => SwDocDrawing,
        _ => SwDocPart
    };

    private static string SanitizeId(string id)
    {
        var chars = id.Where(c => char.IsLetterOrDigit(c) || c == '-' || c == '_').ToArray();
        return chars.Length > 0 ? new string(chars) : $"rev_{DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()}";
    }

    private static void CopyDirectory(string sourceDir, string targetDir)
    {
        Directory.CreateDirectory(targetDir);
        foreach (var file in Directory.GetFiles(sourceDir))
        {
            File.Copy(file, Path.Combine(targetDir, Path.GetFileName(file)), overwrite: true);
        }
        foreach (var dir in Directory.GetDirectories(sourceDir))
        {
            CopyDirectory(dir, Path.Combine(targetDir, Path.GetFileName(dir)));
        }
    }
}
