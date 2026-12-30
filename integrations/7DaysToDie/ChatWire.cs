using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace Nuanxi.SevenDays
{
    // Only the explicit command reaches this pipe. No network or key handling in the mod.
    internal static class ChatWire
    {
        internal const string PipeName = @"\\.\pipe\Nuanxi.SevenDays.Chat.v1";
        internal const int MaxChars = 400;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        internal static bool Parse(string line, out string question)
        {
            question = "";
            if (String.IsNullOrEmpty(line)) return false;
            string s = line.TrimStart();
            if (s.Length < 3 || (s[0] != '/' && s[0] != '／')) return false;
            string prefix = s.Substring(1, 2);
            bool latin = String.Equals(prefix, "nx", StringComparison.OrdinalIgnoreCase);
            if (!latin && prefix != "暖汐") return false;
            // Do not steal other slash commands such as /nxmap or /nx2.
            if (latin && s.Length > 3 && s[3] < 128 && (Char.IsLetterOrDigit(s[3]) || s[3] == '_' || s[3] == '-'))
                return false;
            question = s.Substring(3).Trim().TrimStart(':', '：').Trim();
            return true;
        }

        internal static string Plain(string text)
        {
            if (String.IsNullOrEmpty(text)) return "";
            var clean = new StringBuilder();
            foreach (char c in text)
            {
                if (Char.IsControl(c) || c == '\u2028' || c == '\u2029') clean.Append(' ');
                else if (c == '[') clean.Append('【');
                else if (c == ']') clean.Append('】');
                else if (c == '<') clean.Append('＜');
                else if (c == '>') clean.Append('＞');
                else clean.Append(c);
            }
            return clean.ToString().Trim();
        }

        internal static string Ask(string text)
        {
            try { return Exchange(text); }
            catch (TimeoutException) { return "等待超时。请检查暖汐和 AI 接口，稍后重试。"; }
            catch (Exception) { return "暖汐连接中断。请检查桌宠是否运行，消息未发给游戏频道。"; }
        }

        private static string Exchange(string text)
        {
            // A local client never impersonates the game on the host.
            IntPtr handle = CreateFileW(PipeName, 0xC0000000, 0, IntPtr.Zero, 3, 0x00100000, IntPtr.Zero);
            if (handle == new IntPtr(-1))
                return Marshal.GetLastWin32Error() == 231 ? "暖汐正在处理上一条消息。" :
                    "没有连到暖汐。请先启动带七日杀聊天功能的暖汐，再输入 /nx ping。";
            try
            {
                uint pid;
                if (!GetNamedPipeServerProcessId(handle, out pid)) throw new IOException();
                using (Process p = Process.GetProcessById((int)pid))
                {
                    string name = Path.GetFileNameWithoutExtension(p.ProcessName);
                    if (!String.Equals(name,"python",StringComparison.OrdinalIgnoreCase) &&
                        !String.Equals(name,"pythonw",StringComparison.OrdinalIgnoreCase))
                        throw new IOException();
                }
                if (Read(handle, 4000) != "NX1") throw new IOException();
                Send(handle, text);
                string reply = Read(handle, 68000);
                try { Send(handle, "OK"); } catch (IOException) { }
                return String.IsNullOrWhiteSpace(reply) ? "这次没有收到文字，请重试。" : reply;
            }
            finally { CloseHandle(handle); }
        }

        private static void Send(IntPtr h, string text)
        {
            byte[] data = Utf8.GetBytes(text);
            uint n;
            if (data.Length == 0 || data.Length > 2048 || !WriteFile(h, data, (uint)data.Length, out n, IntPtr.Zero) || n != data.Length)
                throw new IOException();
        }

        private static string Read(IntPtr h, int timeout)
        {
            var watch = Stopwatch.StartNew();
            while (watch.ElapsedMilliseconds < timeout)
            {
                uint available;
                if (!PeekNamedPipe(h, IntPtr.Zero, 0, IntPtr.Zero, out available, IntPtr.Zero)) throw new IOException();
                if (available > 0)
                {
                    if (available > 4096) throw new IOException();
                    byte[] data = new byte[available];
                    uint n;
                    if (!ReadFile(h, data, available, out n, IntPtr.Zero) || n == 0) throw new IOException();
                    return Utf8.GetString(data, 0, (int)n);
                }
                Thread.Sleep(40);
            }
            throw new TimeoutException();
        }

        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true, SetLastError=true)]
        private static extern IntPtr CreateFileW(string path, uint access, uint share, IntPtr security, uint mode, uint flags, IntPtr templateFile);
        [DllImport("kernel32.dll")] private static extern bool GetNamedPipeServerProcessId(IntPtr h, out uint pid);
        [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr h);
        [DllImport("kernel32.dll")] private static extern bool PeekNamedPipe(IntPtr h, IntPtr data, uint length, IntPtr read, out uint available, IntPtr left);
        [DllImport("kernel32.dll")] private static extern bool WriteFile(IntPtr h, byte[] data, uint len, out uint written, IntPtr ov);
        [DllImport("kernel32.dll")] private static extern bool ReadFile(IntPtr h, [Out] byte[] data, uint len, out uint read, IntPtr ov);
    }
}
