using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("Lyona Subtitle Reader")]
[assembly: AssemblyProduct("Lyona Subtitle Reader")]
[assembly: AssemblyVersion("3.8.1.0")]
[assembly: AssemblyFileVersion("3.8.1.0")]

internal static class Launcher
{
    [STAThread]
    private static int Main()
    {
        string support = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "_internal");
        string app = Path.Combine(support, "app");
        string runtime = Path.Combine(support, "gui");
        string entry = Path.Combine(app, "startup.py");

        try
        {
            if (!File.Exists(entry))
                throw new FileNotFoundException("Распакуйте все файлы ZIP в одну папку.");

            var start = new ProcessStartInfo
            {
                FileName = Path.Combine(runtime, "python.exe"),
                Arguments = "-B -X utf8 \"" + entry + "\"",
                WorkingDirectory = app,
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            start.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, "tcl", "tcl8.6");
            start.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, "tcl", "tk8.6");
            using (Process.Start(start)) { }
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Lyona Subtitle Reader",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
