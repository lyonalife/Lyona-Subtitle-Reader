using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

internal static class Launcher
{
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr job, int informationClass, byte[] information, uint length);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    [STAThread]
    private static int Main()
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(folder, "runtime", "pythonw.exe");
        string script = Path.Combine(folder, "app", "portable_start.py");
        string log = Path.Combine(folder, "data", "logs", "launcher.log");
        IntPtr job = IntPtr.Zero;
        try
        {
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("Распакуйте ZIP целиком и запустите EXE из распакованной папки.");

            Directory.CreateDirectory(Path.GetDirectoryName(log));
            if (File.Exists(log) && new FileInfo(log).Length > 256000)
                File.Delete(log);
            File.AppendAllText(log, DateTimeOffset.Now.ToString("o") + " · Startup" + Environment.NewLine);
            var start = new ProcessStartInfo(python, "-B -X utf8 \"" + script + "\"");
            start.WorkingDirectory = folder;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            job = CreateJobObject(IntPtr.Zero, null);
            // JOBOBJECT_EXTENDED_LIMIT_INFORMATION for an x64 process.
            byte[] limits = new byte[144];
            BitConverter.GetBytes(0x2000U).CopyTo(limits, 16); // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            bool jobReady = job != IntPtr.Zero && SetInformationJobObject(job, 9, limits, (uint)limits.Length);
            using (Process child = Process.Start(start))
            {
                if (jobReady)
                    AssignProcessToJobObject(job, child.Handle);
                child.WaitForExit();
                if (child.ExitCode != 0)
                    throw new InvalidOperationException("Ошибка запуска 0x" + child.ExitCode.ToString("X8") + ". Подробности в data\\logs\\lyona.log.");
            }
            return 0;
        }
        catch (Exception error)
        {
            try { File.AppendAllText(log, error.ToString() + Environment.NewLine); }
            catch (Exception) { }
            MessageBox.Show(error.Message, "Lyona Subtitle Reader", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            if (job != IntPtr.Zero)
                CloseHandle(job);
        }
    }
}
