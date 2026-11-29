using AsmResolver.DotNet;
using AsmResolver.PE.DotNet.Metadata.Tables;

if (args.Length < 1)
{
    Console.Error.WriteLine("Usage: TypeForwardFix <Managed directory> [type names; default: MonoBehaviour]");
    return 1;
}
var path = Path.Combine(Path.GetFullPath(args[0]), "UnityEngine.dll");
var module = ModuleDefinition.FromFile(path);
var core = ModuleDefinition.FromFile(Path.Combine(Path.GetDirectoryName(path)!, "UnityEngine.CoreModule.dll"));
if (module.Assembly?.Name != "UnityEngine" || core.Assembly?.Name != "UnityEngine.CoreModule")
    throw new InvalidDataException("Unexpected assembly identity; restore the original facade before patching.");
var target = core.Assembly.ToAssemblyReference();
Console.WriteLine($"Facade: {module.Assembly.FullName}; target: {target.FullName}");
var reference = module.AssemblyReferences.FirstOrDefault(r => r.FullName == target.FullName);
if (reference is null)
{
    reference = target;
    module.AssemblyReferences.Add(reference);
}
var names = args.Length > 1 ? args.Skip(1).Distinct().ToArray() : new[] { "MonoBehaviour" };
var changed = false;
foreach (var name in names)
{
    if (!core.TopLevelTypes.Any(t => t.Namespace == "UnityEngine" && t.Name == name))
        throw new InvalidDataException($"UnityEngine.{name} is not defined in CoreModule.");
    var existing = module.ExportedTypes.Where(t => t.Namespace == "UnityEngine" && t.Name == name).ToArray();
    if (existing.Length > 1 || (existing.Length == 1 &&
        (existing[0].Attributes != TypeAttributes.Forwarder ||
         existing[0].Implementation is not AssemblyReference r || r.FullName != target.FullName)))
        throw new InvalidDataException($"Conflicting export for UnityEngine.{name}; no file written.");
    if (existing.Length == 1) continue;
    module.ExportedTypes.Add(new ExportedType(reference, "UnityEngine", name) { Attributes = TypeAttributes.Forwarder });
    Console.WriteLine($"Added UnityEngine.{name} -> {target.FullName}");
    changed = true;
}
if (!changed)
{
    Console.WriteLine("Already correct; no file written.");
    return 0;
}
var temporary = path + ".typeforward.tmp";
try
{
    module.Write(temporary);
    var check = ModuleDefinition.FromFile(temporary);
    foreach (var name in names)
        if (!check.ExportedTypes.Any(t => t.Namespace == "UnityEngine" && t.Name == name &&
            t.Attributes == TypeAttributes.Forwarder && t.Implementation is AssemblyReference r && r.FullName == target.FullName))
            throw new InvalidDataException($"Written forwarder failed verification: {name}");
    if (!File.Exists(path + ".before-typeforward.bak")) File.Copy(path, path + ".before-typeforward.bak");
    File.Move(temporary, path, overwrite: true);
}
finally
{
    if (File.Exists(temporary)) File.Delete(temporary);
}
Console.WriteLine("Saved and verified " + path);
return 0;

