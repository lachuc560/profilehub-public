#!/usr/bin/env python3
"""Build the ProfileHub Desktop Application package for Windows (x64).

Produces a portable & installable Windows application bundle
(`build/ProfileHub-Client-windows-x64.zip`) requiring no Python, no Node.js,
and no Administrator rights on the staff PC:

  ProfileHub/
    ProfileHub.exe                 native WinExe launcher (runs directly)
    ProfileHub-Setup.exe           native WinForms GUI installer
    HUONG_DAN_TEST_WINDOWS.md      tester guide
    _internal/
      AppIcon.ico
      client.defaults.json
      README-WINDOWS.txt
      CHECK.cmd
      RUN-DEBUG.cmd
      UNINSTALL.cmd
      runtime/                     branded embedded runtime (ProfileHub.exe / ProfileHubConsole.exe)
      app/                         ProfileHub client, web dashboard, and shardx personas
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
STAGE_NAME = "ProfileHub"
ARCHIVE_BASE = "ProfileHub-Client-windows-x64"
EXE_NAME = "ProfileHub-Setup-Windows-x64.exe"
DEFAULT_SERVER_URL = "https://profilehub.example.com"

PY_VERSION = "3.12.10"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
PY_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"

DEPS = [
    "aiohttp",
    "httpx",
    "playwright",
    "psutil",
    "cryptography",
    "requests[socks]",
    "psycopg[binary]",
    "tzdata",
    "pythonnet",
]
PYWEBVIEW = "pywebview==6.2.1"
SDIST_ONLY = ("proxy_tools", "bottle")
WHEEL_ARGS = [
    "--only-binary=:all:",
    "--platform",
    "win_amd64",
    "--python-version",
    "3.12",
    "--implementation",
    "cp",
    "--abi",
    "cp312",
    "-q",
]

LAUNCHER_CS = r"""// ProfileHub.exe — native Windows application launcher (no console window).
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("ProfileHub")]
[assembly: AssemblyProduct("ProfileHub")]
[assembly: AssemblyDescription("ProfileHub Desktop Application")]
[assembly: AssemblyCompany("ProfileHub")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

static class Launcher
{
    static string QuoteArg(string a)
    {
        if (string.IsNullOrEmpty(a)) return "\"\"";
        if (a.IndexOfAny(new[] { ' ', '\t', '"', '\n', '\v' }) < 0) return a;
        var sb = new StringBuilder();
        sb.Append('"');
        int bs = 0;
        foreach (char c in a)
        {
            if (c == '\\') { bs++; continue; }
            if (c == '"') { sb.Append('\\', bs * 2 + 1).Append('"'); bs = 0; continue; }
            if (bs > 0) { sb.Append('\\', bs); bs = 0; }
            sb.Append(c);
        }
        if (bs > 0) sb.Append('\\', bs * 2);
        sb.Append('"');
        return sb.ToString();
    }

    [STAThread]
    static void Main(string[] args)
    {
        string root = Path.GetDirectoryName(Application.ExecutablePath);
        string internalDir = Path.Combine(root, "_internal");
        string runtimeExe = Path.Combine(internalDir, "runtime", "ProfileHub.exe");
        string appDir = Path.Combine(internalDir, "app");

        if (!File.Exists(runtimeExe))
        {
            MessageBox.Show(
                "Thieu tep khoi chay _internal\\runtime\\ProfileHub.exe.\nVui long giai nen day du hoac chay ProfileHub-Setup.exe.",
                "ProfileHub",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }

        var argSb = new StringBuilder("-m profilehub.desktop_client");
        foreach (string a in args)
        {
            argSb.Append(' ').Append(QuoteArg(a));
        }

        var psi = new ProcessStartInfo(runtimeExe, argSb.ToString());
        psi.WorkingDirectory = root;
        psi.UseShellExecute = false;
        psi.EnvironmentVariables["PYTHONPATH"] = appDir;
        psi.EnvironmentVariables["PROFILEHUB_WEB_DIR"] = Path.Combine(appDir, "web");
        psi.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        string dataMarker = Path.Combine(internalDir, "data_dir.txt");
        if (File.Exists(dataMarker))
        {
            try
            {
                string raw = File.ReadAllText(dataMarker).Trim();
                if (!string.IsNullOrEmpty(raw))
                {
                    string dataDir = Path.IsPathRooted(raw) ? raw : Path.GetFullPath(Path.Combine(root, raw));
                    psi.EnvironmentVariables["PROFILEHUB_DATA_DIR"] = dataDir;
                    psi.EnvironmentVariables["PROFILEHUB_CLIENT_STATE_DIR"] = Path.Combine(dataDir, "client");
                    psi.EnvironmentVariables["PROFILEHUB_ENGINES_DIR"] = Path.Combine(dataDir, "engines");
                    psi.EnvironmentVariables["PROFILEHUB_ENGINE_DIR"] = Path.Combine(dataDir, "engine");
                }
            }
            catch { }
        }
        try
        {
            Process.Start(psi);
        }
        catch (Exception e)
        {
            MessageBox.Show(
                "Khong mo duoc ProfileHub.\n" + e.Message,
                "ProfileHub",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }
}
"""

SETUP_CS = r"""// ProfileHub-Setup.exe — Windows GUI installer (no console window, no admin required).
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("ProfileHub Setup")]
[assembly: AssemblyProduct("ProfileHub")]
[assembly: AssemblyDescription("Cai dat ung dung ProfileHub cho Windows")]
[assembly: AssemblyCompany("ProfileHub")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

sealed class SetupForm : Form
{
    readonly string _srcDir;
    readonly string _defaultDestDir;
    string _destDir;
    readonly Label _titleLabel;
    readonly Label _pathLabel;
    readonly TextBox _pathBox;
    readonly Button _browseBtn;
    readonly CheckBox _storeDataHereCheck;
    readonly Label _dataHintLabel;
    readonly Label _statusLabel;
    readonly ProgressBar _progress;
    readonly Button _installBtn;
    readonly Button _cancelBtn;
    bool _installing;

    public SetupForm(string srcDir)
    {
        _srcDir = srcDir;
        _defaultDestDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Programs",
            "ProfileHub"
        );
        _destDir = _defaultDestDir;
        try
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\ProfileHubClient"))
            {
                if (key != null)
                {
                    string prev = key.GetValue("InstallLocation") as string;
                    if (!string.IsNullOrWhiteSpace(prev)) _destDir = prev.Trim();
                }
            }
        }
        catch { }

        Text = "Cai dat ProfileHub";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = true;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(500, 285);
        Font = new Font("Segoe UI", 9.5f);

        string icoPath = Path.Combine(_srcDir, "_internal", "AppIcon.ico");
        if (File.Exists(icoPath))
        {
            try { Icon = new Icon(icoPath); } catch { }
        }

        _titleLabel = new Label
        {
            Text = "Cai dat ung dung ProfileHub Desktop",
            Font = new Font("Segoe UI", 11.5f, FontStyle.Bold),
            Location = new Point(22, 16),
            Size = new Size(456, 26),
        };

        _pathLabel = new Label
        {
            Text = "Thu muc cai dat (co the chon o D, E... de giam tai o C):",
            Location = new Point(22, 50),
            Size = new Size(456, 20),
        };

        _pathBox = new TextBox
        {
            Text = _destDir,
            Location = new Point(22, 72),
            Size = new Size(366, 24),
        };

        _browseBtn = new Button
        {
            Text = "Chon...",
            Location = new Point(394, 70),
            Size = new Size(84, 26),
        };
        _browseBtn.Click += OnBrowseClick;

        _storeDataHereCheck = new CheckBox
        {
            Text = "Luu nhan trinh duyet & du lieu tai thu muc nay (khong ton o C)",
            Location = new Point(22, 106),
            Size = new Size(456, 22),
            Checked = !IsDefaultInstallDir(_destDir),
        };
        _storeDataHereCheck.CheckedChanged += (s, e) => UpdateDataHint();
        _pathBox.TextChanged += (s, e) =>
        {
            _storeDataHereCheck.Checked = !IsDefaultInstallDir(_pathBox.Text);
            UpdateDataHint();
        };

        _dataHintLabel = new Label
        {
            Location = new Point(22, 132),
            Size = new Size(456, 20),
            ForeColor = SystemColors.GrayText,
        };
        UpdateDataHint();

        _statusLabel = new Label
        {
            Text = "San sang cai dat ProfileHub.",
            Location = new Point(22, 160),
            Size = new Size(456, 24),
        };

        _progress = new ProgressBar
        {
            Location = new Point(22, 188),
            Size = new Size(456, 22),
            Style = ProgressBarStyle.Continuous,
            Minimum = 0,
            Maximum = 100,
            Value = 0,
        };

        _installBtn = new Button
        {
            Text = "Cai dat",
            Location = new Point(292, 230),
            Size = new Size(92, 32),
        };
        _installBtn.Click += OnInstallClick;

        _cancelBtn = new Button
        {
            Text = "Dong",
            Location = new Point(390, 230),
            Size = new Size(88, 32),
        };
        _cancelBtn.Click += (s, e) => { if (!_installing) Close(); };

        Controls.Add(_titleLabel);
        Controls.Add(_pathLabel);
        Controls.Add(_pathBox);
        Controls.Add(_browseBtn);
        Controls.Add(_storeDataHereCheck);
        Controls.Add(_dataHintLabel);
        Controls.Add(_statusLabel);
        Controls.Add(_progress);
        Controls.Add(_installBtn);
        Controls.Add(_cancelBtn);
        AcceptButton = _installBtn;
        CancelButton = _cancelBtn;
    }

    bool IsDefaultInstallDir(string path)
    {
        try
        {
            string normA = Path.GetFullPath((path ?? "").Trim()).TrimEnd('\\');
            string normB = Path.GetFullPath(_defaultDestDir).TrimEnd('\\');
            return string.Equals(normA, normB, StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return false;
        }
    }

    void UpdateDataHint()
    {
        string cur = (_pathBox.Text ?? "").Trim();
        string defaultData = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ProfileHub"
        );
        string target = _storeDataHereCheck.Checked && !string.IsNullOrEmpty(cur)
            ? Path.Combine(cur.TrimEnd('\\') + (cur.EndsWith(":") ? "\\" : ""), "data")
            : defaultData;
        _dataHintLabel.Text = "Noi luu nhan & du lieu: " + target;
    }

    void OnBrowseClick(object sender, EventArgs e)
    {
        using (var dlg = new FolderBrowserDialog())
        {
            dlg.Description = "Chon o dia hoac thu muc cai dat ProfileHub";
            dlg.ShowNewFolderButton = true;
            try
            {
                string cur = (_pathBox.Text ?? "").Trim();
                if (!string.IsNullOrEmpty(cur) && Directory.Exists(cur))
                    dlg.SelectedPath = cur;
            }
            catch { }
            if (dlg.ShowDialog(this) == DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
            {
                string sel = dlg.SelectedPath.Trim();
                string leaf = Path.GetFileName(sel.TrimEnd('\\'));
                if (!string.Equals(leaf, "ProfileHub", StringComparison.OrdinalIgnoreCase))
                {
                    sel = Path.Combine(sel.TrimEnd('\\') + (sel.EndsWith(":") ? "\\" : ""), "ProfileHub");
                }
                _pathBox.Text = sel;
            }
        }
    }

    void SetProgress(int pct, string text)
    {
        if (IsDisposed) return;
        BeginInvoke((Action)(() =>
        {
            if (IsDisposed) return;
            _progress.Value = Math.Max(0, Math.Min(100, pct));
            _statusLabel.Text = text;
        }));
    }

    static bool HasRunningTargetProcess(string destDir)
    {
        string prefix = Path.GetFullPath(destDir).TrimEnd('\\') + "\\";
        foreach (var proc in Process.GetProcesses())
        {
            try
            {
                string path = proc.MainModule != null ? proc.MainModule.FileName : null;
                if (!string.IsNullOrEmpty(path) && path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            catch { }
        }
        return false;
    }

    static void StopTargetProcesses(string destDir)
    {
        string prefix = Path.GetFullPath(destDir).TrimEnd('\\') + "\\";
        foreach (var proc in Process.GetProcesses())
        {
            try
            {
                string path = proc.MainModule != null ? proc.MainModule.FileName : null;
                if (!string.IsNullOrEmpty(path) && path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                {
                    proc.Kill();
                    proc.WaitForExit(4000);
                }
            }
            catch { }
        }
    }

    static void CopyDirectory(string src, string dst, Action<int, int> onFile, ref int done, int total)
    {
        Directory.CreateDirectory(dst);
        foreach (string file in Directory.GetFiles(src))
        {
            string name = Path.GetFileName(file);
            File.Copy(file, Path.Combine(dst, name), true);
            done++;
            onFile(done, total);
        }
        foreach (string sub in Directory.GetDirectories(src))
        {
            string name = Path.GetFileName(sub);
            CopyDirectory(sub, Path.Combine(dst, name), onFile, ref done, total);
        }
    }

    static void CreateShortcut(string lnkPath, string targetExe, string workDir, string iconPath)
    {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        if (shellType == null) return;
        object shell = Activator.CreateInstance(shellType);
        object sc = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnkPath });
        Type scType = sc.GetType();
        scType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { targetExe });
        scType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workDir });
        scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { File.Exists(iconPath) ? iconPath : targetExe });
        scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
    }

    void OnInstallClick(object sender, EventArgs e)
    {
        if (_installing) return;

        string srcExe = Path.Combine(_srcDir, "ProfileHub.exe");
        string srcInternal = Path.Combine(_srcDir, "_internal");
        if (!File.Exists(srcExe) || !Directory.Exists(srcInternal))
        {
            MessageBox.Show(
                "Goi cai dat bi thieu ProfileHub.exe hoac _internal.\nVui long giai nen day du file .zip truoc khi chay.",
                "ProfileHub Setup",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }

        string chosen = (_pathBox.Text ?? "").Trim();
        try
        {
            if (string.IsNullOrEmpty(chosen) || !Path.IsPathRooted(chosen))
                throw new ArgumentException("Duong dan khong hop le.");
            string rootPath = Path.GetPathRoot(chosen);
            if (string.IsNullOrEmpty(rootPath) || !Directory.Exists(rootPath))
                throw new DirectoryNotFoundException("O dia khong ton tai: " + rootPath);
            _destDir = Path.GetFullPath(chosen);
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "Thu muc cai dat khong hop le:\n" + ex.Message,
                "ProfileHub Setup",
                MessageBoxButtons.OK,
                MessageBoxIcon.Warning
            );
            return;
        }
        bool storeDataHere = _storeDataHereCheck.Checked;

        if (HasRunningTargetProcess(_destDir))
        {
            var r = MessageBox.Show(
                "ProfileHub dang mo tren may nay.\nDong ProfileHub de tiep tuc cai dat ban moi?",
                "ProfileHub Setup",
                MessageBoxButtons.OKCancel,
                MessageBoxIcon.Question
            );
            if (r != DialogResult.OK) return;
            StopTargetProcesses(_destDir);
        }

        _installing = true;
        _pathBox.Enabled = false;
        _browseBtn.Enabled = false;
        _storeDataHereCheck.Enabled = false;
        _installBtn.Enabled = false;
        _cancelBtn.Enabled = false;
        _statusLabel.Text = "Dang chuan bi tep cai dat...";

        ThreadPool.QueueUserWorkItem(_ =>
        {
            try
            {
                SetProgress(5, "Dang don thu muc cai dat cu...");
                Directory.CreateDirectory(_destDir);
                foreach (string oldDir in new[] { "python", "app", "_internal" })
                {
                    string p = Path.Combine(_destDir, oldDir);
                    if (Directory.Exists(p)) Directory.Delete(p, true);
                }
                foreach (string oldFile in new[] { "INSTALL.cmd", "CHECK.cmd", "RUN-DEBUG.cmd", "UNINSTALL.cmd", "win_client_launcher.cs", "README-WINDOWS.txt", "AppIcon.ico" })
                {
                    string p = Path.Combine(_destDir, oldFile);
                    if (File.Exists(p)) File.Delete(p);
                }
                string clientStateDir = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "ProfileHub",
                    "client"
                );
                string staleUpdates = Path.Combine(clientStateDir, "updates");
                if (Directory.Exists(staleUpdates))
                {
                    try { Directory.Delete(staleUpdates, true); } catch { }
                }
                string clientCfg = Path.Combine(clientStateDir, "client.json");
                if (File.Exists(clientCfg))
                {
                    try
                    {
                        string cfgText = File.ReadAllText(clientCfg);
                        if (cfgText.IndexOf("legacy.example.invalid", StringComparison.OrdinalIgnoreCase) >= 0 ||
                            cfgText.IndexOf("legacy.example.invalid", StringComparison.OrdinalIgnoreCase) >= 0 ||
                            cfgText.IndexOf("legacy.example.invalid", StringComparison.OrdinalIgnoreCase) >= 0)
                            File.Delete(clientCfg);
                    }
                    catch { }
                }

                string[] files = Directory.GetFiles(srcInternal, "*", SearchOption.AllDirectories);
                int total = Math.Max(1, files.Length + 2);
                int done = 0;

                File.Copy(srcExe, Path.Combine(_destDir, "ProfileHub.exe"), true);
                done++;
                string guideSrc = Path.Combine(_srcDir, "HUONG_DAN_TEST_WINDOWS.md");
                if (File.Exists(guideSrc))
                {
                    File.Copy(guideSrc, Path.Combine(_destDir, "HUONG_DAN_TEST_WINDOWS.md"), true);
                }
                done++;

                SetProgress(10, "Dang chep ung dung ProfileHub...");
                CopyDirectory(
                    srcInternal,
                    Path.Combine(_destDir, "_internal"),
                    (d, t) =>
                    {
                        if (d % 25 == 0 || d == t)
                        {
                            int pct = 10 + (int)(d * 80.0 / t);
                            SetProgress(pct, string.Format("Dang chep ung dung... ({0}/{1})", d, t));
                        }
                    },
                    ref done,
                    total
                );

                SetProgress(90, "Dang cau hinh noi luu du lieu...");
                string markerPath = Path.Combine(_destDir, "_internal", "data_dir.txt");
                if (storeDataHere)
                {
                    string customDataDir = Path.Combine(_destDir, "data");
                    Directory.CreateDirectory(customDataDir);
                    File.WriteAllText(markerPath, "data\n");
                    string customUpdates = Path.Combine(customDataDir, "client", "updates");
                    if (Directory.Exists(customUpdates))
                    {
                        try { Directory.Delete(customUpdates, true); } catch { }
                    }
                }
                else if (File.Exists(markerPath))
                {
                    File.Delete(markerPath);
                }

                SetProgress(92, "Dang tao shortcut Desktop va Start Menu...");
                string targetExe = Path.Combine(_destDir, "ProfileHub.exe");
                string iconPath = Path.Combine(_destDir, "_internal", "AppIcon.ico");
                string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                string startMenu = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                    "Microsoft",
                    "Windows",
                    "Start Menu",
                    "Programs"
                );
                Directory.CreateDirectory(desktop);
                Directory.CreateDirectory(startMenu);
                CreateShortcut(Path.Combine(desktop, "ProfileHub.lnk"), targetExe, _destDir, iconPath);
                CreateShortcut(Path.Combine(startMenu, "ProfileHub.lnk"), targetExe, _destDir, iconPath);

                SetProgress(96, "Dang dang ky ung dung trong Windows...");
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\ProfileHubClient"))
                {
                    if (key != null)
                    {
                        key.SetValue("DisplayName", "ProfileHub");
                        key.SetValue("DisplayVersion", "1.0.0");
                        key.SetValue("Publisher", "ProfileHub");
                        key.SetValue("InstallLocation", _destDir);
                        key.SetValue("DisplayIcon", File.Exists(iconPath) ? iconPath : targetExe);
                        key.SetValue("UninstallString", Path.Combine(_destDir, "_internal", "UNINSTALL.cmd"));
                    }
                }

                SetProgress(100, "Cai dat hoan tat!");
                BeginInvoke((Action)(() =>
                {
                    _installing = false;
                    var openNow = MessageBox.Show(
                        "Cai dat ProfileHub hoan tat!\nBan co muon mo ProfileHub ngay bay gio khong?",
                        "ProfileHub Setup",
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Information
                    );
                    if (openNow == DialogResult.Yes)
                    {
                        try
                        {
                            Process.Start(new ProcessStartInfo(targetExe) { WorkingDirectory = _destDir });
                        }
                        catch { }
                    }
                    Close();
                }));
            }
            catch (Exception ex)
            {
                BeginInvoke((Action)(() =>
                {
                    _installing = false;
                    _pathBox.Enabled = true;
                    _browseBtn.Enabled = true;
                    _storeDataHereCheck.Enabled = true;
                    _installBtn.Enabled = true;
                    _cancelBtn.Enabled = true;
                    MessageBox.Show(
                        "Cai dat gap loi:\n" + ex.Message,
                        "ProfileHub Setup",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                }));
            }
        });
    }
}

static class Program
{
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string srcDir = Path.GetDirectoryName(Application.ExecutablePath);
        Application.Run(new SetupForm(srcDir));
    }
}
"""

CHECK_CMD = r"""@echo off
setlocal
set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
cd /d "%ROOT%"
set PYTHONPATH=%ROOT%\_internal\app
set PROFILEHUB_WEB_DIR=%ROOT%\_internal\app\web
set PYTHONNOUSERSITE=1
set PYTHONDONTWRITEBYTECODE=1
if exist "%ROOT%\_internal\data_dir.txt" (
  set "PROFILEHUB_DATA_DIR=%ROOT%\data"
  set "PROFILEHUB_CLIENT_STATE_DIR=%ROOT%\data\client"
  set "PROFILEHUB_ENGINES_DIR=%ROOT%\data\engines"
  set "PROFILEHUB_ENGINE_DIR=%ROOT%\data\engine"
)
"%ROOT%\_internal\runtime\ProfileHubConsole.exe" -m profilehub.desktop_client --check %*
echo.
pause
"""

RUN_DEBUG_CMD = r"""@echo off
setlocal
set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
cd /d "%ROOT%"
set PYTHONPATH=%ROOT%\_internal\app
set PROFILEHUB_WEB_DIR=%ROOT%\_internal\app\web
set PYTHONNOUSERSITE=1
set PYTHONDONTWRITEBYTECODE=1
set PROFILEHUB_CONSOLE_LOG=1
if exist "%ROOT%\_internal\data_dir.txt" (
  set "PROFILEHUB_DATA_DIR=%ROOT%\data"
  set "PROFILEHUB_CLIENT_STATE_DIR=%ROOT%\data\client"
  set "PROFILEHUB_ENGINES_DIR=%ROOT%\data\engines"
  set "PROFILEHUB_ENGINE_DIR=%ROOT%\data\engine"
)
"%ROOT%\_internal\runtime\ProfileHubConsole.exe" -m profilehub.desktop_client %*
echo.
pause
"""

UNINSTALL_CMD = r"""@echo off
setlocal
title ProfileHub - Go cai dat
set "DEST=%~dp0.."
for %%I in ("%DEST%") do set "DEST=%%~fI"
echo Go ProfileHub khoi may nay?
echo   Ung dung: %DEST%
choice /C YN /M "Xac nhan go cai dat"
if errorlevel 2 goto :eof
del "%USERPROFILE%\Desktop\ProfileHub.lnk" 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\ProfileHub.lnk" 2>nul
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\ProfileHubClient" /f >nul 2>&1
timeout /t 1 >nul
rmdir /S /Q "%DEST%\_internal" 2>nul
del /Q "%DEST%\ProfileHub.exe" "%DEST%\HUONG_DAN_TEST_WINDOWS.md" 2>nul
rmdir "%DEST%" 2>nul
echo Da go ung dung. Du lieu nguoi dung van duoc giu nguyen.
pause
"""

README_TXT = """ProfileHub Desktop Application cho Windows (x64)
================================================

Cài đặt / Chạy nhanh (không cần quyền Admin):
1. Giải nén toàn bộ file .zip này ra một thư mục (ví dụ C:\\ProfileHub hoặc Desktop).
2. Nhấp đúp ProfileHub-Setup.exe để cài đặt vào Windows và tạo icon ngoài Desktop
   (hoặc nhấp đúp thẳng ProfileHub.exe để chạy ngay không cần cài).
3. Mở icon ProfileHub ngoài Desktop, đăng nhập tài khoản để dùng ngay.

Lưu ý:
- Lần đầu mở, ứng dụng tự tải nhân trình duyệt (Aliasmode 159) về %LOCALAPPDATA%\\ProfileHub\\engines.
- Nếu cần kiểm tra kết nối/lỗi: mở thư mục _internal\\ rồi chạy CHECK.cmd hoặc RUN-DEBUG.cmd,
  hoặc xem log tại %LOCALAPPDATA%\\ProfileHub\\client\\app.log.
- Hướng dẫn test chi tiết theo 3 tài khoản & proxy có sẵn: mở file
  HUONG_DAN_TEST_WINDOWS.md ở thư mục gốc.
"""


def say(msg: str) -> None:
    print(f"[build-win-client] {msg}", flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, text=True, capture_output=True, **kw)
    if proc.returncode:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    return proc


def download(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 1_000_000:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    say(f"tải {url.rsplit('/', 1)[-1]}")
    with urllib.request.urlopen(url, timeout=180) as r, dest.open("wb") as f:
        shutil.copyfileobj(r, f)
    return dest


def verify_sha256(path: Path, expected: str, label: str) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        raise SystemExit(
            f"{label}: sha256 sai\n  có: {digest}\n  mong đợi: {expected}\n  file: {path}"
        )
    say(f"{label}: sha256 ok")


def wheelhouse(*, refresh: bool = False) -> Path:
    house = CACHE / "wheels-client-win64"
    if refresh or not house.is_dir() or not any(house.glob("*.whl")):
        shutil.rmtree(house, ignore_errors=True)
        house.mkdir(parents=True, exist_ok=True)
        say(f"tải {len(DEPS)} wheel cho win_amd64")
        run([sys.executable, "-m", "pip", "download", *WHEEL_ARGS, "-d", str(house), *DEPS])
        say(f"tải {PYWEBVIEW} (--no-deps) và build wheel {', '.join(SDIST_ONLY)}")
        run([sys.executable, "-m", "pip", "download", *WHEEL_ARGS, "--no-deps", "-d", str(house), PYWEBVIEW])
        run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(house), *SDIST_ONLY])
    return house


def patch_pth(runtime_dir: Path) -> None:
    pth = next(runtime_dir.glob("python*._pth"), None)
    if pth is None:
        raise SystemExit("không thấy python*._pth trong bản runtime")
    lines = ["python312.zip", ".", "Lib\\site-packages", "..\\app", "import site"]
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _align4_from_node(body: bytearray) -> None:
    rem = (6 + len(body)) & 3
    if rem:
        body.extend(b"\x00" * (4 - rem))


def _ver_node(key: str, val: bytes, w_type: int, children: list[bytes] | None = None) -> bytes:
    key_b = (key + "\x00").encode("utf-16-le")
    body = bytearray(key_b)
    _align4_from_node(body)
    if val:
        body.extend(val)
        if children:
            _align4_from_node(body)
    if children:
        for idx, ch in enumerate(children):
            body.extend(ch)
            if idx + 1 < len(children):
                _align4_from_node(body)
    total_len = 6 + len(body)
    w_val_len = (len(val) // 2) if (w_type == 1 and val) else len(val)
    return struct.pack("<HHH", total_len, w_val_len, w_type) + bytes(body)


def _build_version_resource(original_filename: str) -> bytes:
    fixed = struct.pack(
        "<13I",
        0xFEEF04BD,  # dwSignature
        0x00010000,  # dwStrucVersion
        0x00010000,  # dwFileVersionMS (1.0)
        0x00000000,  # dwFileVersionLS (0.0)
        0x00010000,  # dwProductVersionMS
        0x00000000,  # dwProductVersionLS
        0x0000003F,  # dwFileFlagsMask
        0x00000000,  # dwFileFlags
        0x00040004,  # dwFileOS (VOS_NT_WINDOWS32)
        0x00000001,  # dwFileType (VFT_APP)
        0x00000000,  # dwFileSubtype
        0x00000000,  # dwFileDateMS
        0x00000000,  # dwFileDateLS
    )
    strings = [
        ("CompanyName", "ProfileHub"),
        ("FileDescription", "ProfileHub"),
        ("FileVersion", "1.0.0.0"),
        ("InternalName", "ProfileHub"),
        ("OriginalFilename", original_filename),
        ("ProductName", "ProfileHub"),
        ("ProductVersion", "1.0.0.0"),
    ]
    str_nodes = [_ver_node(k, (v + "\x00").encode("utf-16-le"), 1) for k, v in strings]
    str_table = _ver_node("040904B0", b"", 1, str_nodes)
    str_info = _ver_node("StringFileInfo", b"", 1, [str_table])
    trans_node = _ver_node("Translation", struct.pack("<HH", 0x0409, 0x04B0), 0)
    var_info = _ver_node("VarFileInfo", b"", 1, [trans_node])
    return _ver_node("VS_VERSION_INFO", fixed, 0, [str_info, var_info])


def brand_windows_exe(exe_path: Path, ico_path: Path, *, original_filename: str) -> None:
    """Strip Authenticode signature, replace icon with AppIcon.ico, and brand VS_VERSION_INFO."""
    if sys.platform != "win32":
        return

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    imagehlp = ctypes.WinDLL("imagehlp", use_last_error=True)

    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    imagehlp.ImageRemoveCertificate.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    imagehlp.ImageRemoveCertificate.restype = wintypes.BOOL
    kernel32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel32.LoadLibraryExW.restype = wintypes.HMODULE
    kernel32.FreeLibrary.argtypes = [wintypes.HMODULE]
    kernel32.FreeLibrary.restype = wintypes.BOOL
    kernel32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    kernel32.BeginUpdateResourceW.restype = wintypes.HANDLE
    kernel32.UpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID, wintypes.WORD, wintypes.LPVOID, wintypes.DWORD]
    kernel32.UpdateResourceW.restype = wintypes.BOOL
    kernel32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    kernel32.EndUpdateResourceW.restype = wintypes.BOOL

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    LOAD_LIBRARY_AS_DATAFILE = 0x00000002
    RT_ICON = 3
    RT_GROUP_ICON = 14
    RT_VERSION = 16
    LANG_EN_US = 0x0409

    # 1. Strip Authenticode signature if present so resource updates are valid
    h_file = kernel32.CreateFileW(str(exe_path), GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
    if h_file == INVALID_HANDLE_VALUE:
        raise SystemExit(f"không mở được {exe_path} để gỡ chữ ký cũ (err={ctypes.get_last_error()})")
    try:
        imagehlp.ImageRemoveCertificate(h_file, 0)
    finally:
        kernel32.CloseHandle(h_file)

    # 2. Enumerate existing icon/version resources so we remove Python's icons cleanly
    existing: list[tuple[int, int | str, int]] = []
    EnumResNameProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, wintypes.LPVOID, wintypes.LPVOID, ctypes.c_ssize_t)
    EnumResLangProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, wintypes.LPVOID, wintypes.LPVOID, wintypes.WORD, ctypes.c_ssize_t)
    kernel32.EnumResourceNamesW.argtypes = [wintypes.HMODULE, wintypes.LPVOID, EnumResNameProc, ctypes.c_ssize_t]
    kernel32.EnumResourceNamesW.restype = wintypes.BOOL
    kernel32.EnumResourceLanguagesW.argtypes = [wintypes.HMODULE, wintypes.LPVOID, wintypes.LPVOID, EnumResLangProc, ctypes.c_ssize_t]
    kernel32.EnumResourceLanguagesW.restype = wintypes.BOOL

    h_mod = kernel32.LoadLibraryExW(str(exe_path), None, LOAD_LIBRARY_AS_DATAFILE)
    if h_mod:
        try:
            def _on_lang(_hm, res_type, res_name, lang_id, _lp):
                existing.append((ctypes.cast(res_type, ctypes.c_void_p).value or 0, res_name, int(lang_id)))
                return True

            cb_lang = EnumResLangProc(_on_lang)

            def _on_name(hm, res_type, res_name_ptr, _lp):
                if res_name_ptr is None:
                    return True
                val = res_name_ptr if isinstance(res_name_ptr, int) else int(res_name_ptr)
                if val < 0x10000:
                    name_arg = ctypes.c_void_p(val)
                    key_name: int | str = val
                else:
                    s_val = ctypes.wstring_at(val)
                    name_arg = ctypes.c_wchar_p(s_val)
                    key_name = s_val
                kernel32.EnumResourceLanguagesW(hm, res_type, name_arg, cb_lang, 0)
                return True

            cb_name = EnumResNameProc(_on_name)
            for rtype in (RT_GROUP_ICON, RT_ICON, RT_VERSION):
                kernel32.EnumResourceNamesW(h_mod, ctypes.c_void_p(rtype), cb_name, 0)
        finally:
            kernel32.FreeLibrary(h_mod)

    # 3. Parse AppIcon.ico
    ico_raw = ico_path.read_bytes()
    _rsv, ico_type, count = struct.unpack_from("<HHH", ico_raw, 0)
    if ico_type != 1 or count == 0:
        raise SystemExit(f"AppIcon.ico không hợp lệ: {ico_path}")

    grp = bytearray(struct.pack("<HHH", 0, 1, count))
    icon_images: list[tuple[int, bytes]] = []
    for idx in range(count):
        w, h, colors, rsv, planes, bitcount, bytes_in_res, img_offset = struct.unpack_from("<BBBBHHII", ico_raw, 6 + idx * 16)
        icon_id = idx + 1
        img_data = ico_raw[img_offset : img_offset + bytes_in_res]
        icon_images.append((icon_id, img_data))
        grp.extend(struct.pack("<BBBBHHIH", w, h, colors, rsv, planes or 1, bitcount or 32, bytes_in_res, icon_id))

    # 4. Update PE resources
    kernel32.BeginUpdateResourceW.restype = wintypes.HANDLE
    h_upd = kernel32.BeginUpdateResourceW(str(exe_path), False)
    if not h_upd:
        raise SystemExit(f"BeginUpdateResourceW thất bại trên {exe_path} (err={ctypes.get_last_error()})")

    committed = False
    try:
        for rtype, rname, lang_id in existing:
            name_arg = ctypes.c_void_p(rname) if isinstance(rname, int) else ctypes.c_wchar_p(rname)
            kernel32.UpdateResourceW(h_upd, ctypes.c_void_p(rtype), name_arg, lang_id, None, 0)

        for icon_id, img_data in icon_images:
            ok = kernel32.UpdateResourceW(
                h_upd, ctypes.c_void_p(RT_ICON), ctypes.c_void_p(icon_id), LANG_EN_US, img_data, len(img_data)
            )
            if not ok:
                raise SystemExit(f"UpdateResourceW(RT_ICON {icon_id}) lỗi (err={ctypes.get_last_error()})")

        grp_bytes = bytes(grp)
        ok = kernel32.UpdateResourceW(
            h_upd, ctypes.c_void_p(RT_GROUP_ICON), ctypes.c_void_p(1), LANG_EN_US, grp_bytes, len(grp_bytes)
        )
        if not ok:
            raise SystemExit(f"UpdateResourceW(RT_GROUP_ICON) lỗi (err={ctypes.get_last_error()})")

        ver_bytes = _build_version_resource(original_filename)
        ok = kernel32.UpdateResourceW(
            h_upd, ctypes.c_void_p(RT_VERSION), ctypes.c_void_p(1), LANG_EN_US, ver_bytes, len(ver_bytes)
        )
        if not ok:
            raise SystemExit(f"UpdateResourceW(RT_VERSION) lỗi (err={ctypes.get_last_error()})")

        ok = kernel32.EndUpdateResourceW(h_upd, False)
        if not ok:
            raise SystemExit(f"EndUpdateResourceW thất bại trên {exe_path} (err={ctypes.get_last_error()})")
        committed = True
    finally:
        if not committed:
            kernel32.EndUpdateResourceW(h_upd, True)


def compile_win_exes(stage: Path, ico: Path) -> None:
    if sys.platform != "win32":
        say("không phải Windows host — bỏ qua biên dịch ProfileHub.exe & ProfileHub-Setup.exe")
        return
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    csc = windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        raise SystemExit(f"không tìm thấy trình biên dịch C# tại {csc}")

    with tempfile.TemporaryDirectory(prefix="ph-cs-") as tmp:
        tmp_dir = Path(tmp)
        launcher_cs = tmp_dir / "win_client_launcher.cs"
        setup_cs = tmp_dir / "win_client_setup.cs"
        launcher_cs.write_text(LAUNCHER_CS, encoding="utf-8", newline="\n")
        setup_cs.write_text(SETUP_CS, encoding="utf-8", newline="\n")

        icon_flag = [f"/win32icon:{ico}"] if ico.is_file() else []

        launcher_out = stage / "ProfileHub.exe"
        run([str(csc), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", *icon_flag, f"/out:{launcher_out}", str(launcher_cs)])
        say(f"đã biên dịch {launcher_out.name}")

        setup_out = stage / "ProfileHub-Setup.exe"
        run([
            str(csc),
            "/nologo",
            "/target:winexe",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            *icon_flag,
            f"/out:{setup_out}",
            str(setup_cs),
        ])
        say(f"đã biên dịch {setup_out.name}")


SFX_SETUP_CS = r"""// ProfileHub-Setup-Windows-x64.exe — single-file self-extracting Windows installer.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("ProfileHub Setup")]
[assembly: AssemblyProduct("ProfileHub")]
[assembly: AssemblyDescription("ProfileHub Desktop Installer")]
[assembly: AssemblyCompany("ProfileHub")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

sealed class SfxForm : Form
{
    private readonly Label _label;

    public SfxForm()
    {
        Text = "ProfileHub Setup";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(380, 110);
        Font = new Font("Segoe UI", 9.5f);

        _label = new Label
        {
            Text = "Dang giai nen bo cai ProfileHub...",
            Location = new Point(20, 20),
            Size = new Size(340, 24),
        };
        var bar = new ProgressBar
        {
            Location = new Point(20, 56),
            Size = new Size(340, 20),
            Style = ProgressBarStyle.Marquee,
            MarqueeAnimationSpeed = 28,
        };
        Controls.Add(_label);
        Controls.Add(bar);

        Shown += OnShownStart;
    }

    private void OnShownStart(object sender, EventArgs e)
    {
        ThreadPool.QueueUserWorkItem(_ => RunInstaller());
    }

    private void RunInstaller()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "ProfileHub-SFX-" + Guid.NewGuid().ToString("N"));
        try
        {
            Directory.CreateDirectory(tempDir);
            string fullRoot = Path.GetFullPath(tempDir).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            using (Stream res = Assembly.GetExecutingAssembly().GetManifestResourceStream("ProfileHubPayload.zip"))
            {
                if (res == null) throw new InvalidOperationException("Thieu du lieu cai dat ProfileHubPayload.zip.");
                using (var archive = new ZipArchive(res, ZipArchiveMode.Read))
                {
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        if (string.IsNullOrEmpty(entry.Name)) continue;
                        string destPath = Path.GetFullPath(Path.Combine(tempDir, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                        if (!destPath.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase)) continue;
                        string parent = Path.GetDirectoryName(destPath);
                        if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);
                        using (Stream inStream = entry.Open())
                        using (FileStream outStream = File.Create(destPath))
                        {
                            inStream.CopyTo(outStream);
                        }
                    }
                }
            }

            string setupExe = Path.Combine(tempDir, "ProfileHub", "ProfileHub-Setup.exe");
            if (!File.Exists(setupExe)) throw new FileNotFoundException("Khong tim thay ProfileHub-Setup.exe sau khi giai nen.");

            BeginInvoke((Action)(() => Hide()));
            using (Process proc = Process.Start(new ProcessStartInfo(setupExe) { WorkingDirectory = Path.GetDirectoryName(setupExe) }))
            {
                if (proc != null) proc.WaitForExit();
            }
        }
        catch (Exception ex)
        {
            MessageBox.Show("Khong the cai dat ProfileHub:\n" + ex.Message, "ProfileHub Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            try { if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true); } catch { }
            try { BeginInvoke((Action)(() => Close())); } catch { }
        }
    }

    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new SfxForm());
    }
}
"""


def build_single_exe(zip_path: Path, out_exe: Path, ico: Path | None = None) -> Path:
    if sys.platform != "win32":
        raise SystemExit("build_single_exe chỉ chạy trên Windows host")
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    csc = windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        raise SystemExit(f"không tìm thấy trình biên dịch C# tại {csc}")
    if out_exe.exists():
        out_exe.unlink()
    with tempfile.TemporaryDirectory(prefix="ph-sfx-") as tmp:
        sfx_cs = Path(tmp) / "sfx_setup.cs"
        sfx_cs.write_text(SFX_SETUP_CS, encoding="utf-8", newline="\n")
        icon_flag = [f"/win32icon:{ico}"] if ico and ico.is_file() else []
        run([
            str(csc),
            "/nologo",
            "/target:winexe",
            "/optimize+",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll",
            f"/resource:{zip_path},ProfileHubPayload.zip",
            *icon_flag,
            f"/out:{out_exe}",
            str(sfx_cs),
        ])
    say(f"đã đóng gói {out_exe.name} ({out_exe.stat().st_size / (1024 * 1024):.1f} MB)")
    return out_exe


def build(stage: Path, *, server_url: str, with_dev_engines: bool = False, refresh_wheels: bool = False) -> None:
    internal = stage / "_internal"
    internal.mkdir(parents=True, exist_ok=True)

    embed = download(PY_URL, CACHE / f"python-{PY_VERSION}-embed-amd64.zip")
    verify_sha256(embed, PY_SHA256, f"Python {PY_VERSION} embeddable")
    say("giải nén runtime ứng dụng")
    runtime_dir = internal / "runtime"
    with zipfile.ZipFile(embed) as z:
        z.extractall(runtime_dir)

    say("giải nén wheel vào _internal\\runtime\\Lib\\site-packages")
    site = runtime_dir / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for wheel in sorted(wheelhouse(refresh=refresh_wheels).glob("*.whl")):
        with zipfile.ZipFile(wheel) as z:
            z.extractall(site)
    (site / "sitecustomize.py").write_text(
        '''"""Ensure ProfileHub auto-updated code takes precedence even under python*._pth."""
import os
import sys
from pathlib import Path

_pp = os.environ.get("PYTHONPATH")
if _pp:
    for _entry in reversed(_pp.split(os.pathsep)):
        if _entry and _entry not in sys.path:
            sys.path.insert(0, _entry)

_state_override = os.environ.get("PROFILEHUB_CLIENT_STATE_DIR", "").strip()
if _state_override:
    _updates = Path(_state_override).expanduser() / "updates"
else:
    _data_override = os.environ.get("PROFILEHUB_DATA_DIR", "").strip()
    if _data_override:
        _updates = Path(_data_override).expanduser() / "client" / "updates"
    else:
        _local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        _updates = _local / "ProfileHub" / "client" / "updates"
_upd = None
try:
    import json as _json

    _ver = _json.loads((_updates / "active.json").read_text(encoding="utf-8-sig")).get("version")
    if _ver and (_updates / "versions" / str(_ver) / "profilehub" / "__init__.py").is_file():
        _upd = _updates / "versions" / str(_ver)
except Exception:
    _upd = None
if _upd is None and (_updates / "current" / "profilehub" / "__init__.py").is_file():
    _upd = _updates / "current"
if _upd is not None:
    _upd_s = str(_upd)
    if _upd_s in sys.path:
        sys.path.remove(_upd_s)
    sys.path.insert(0, _upd_s)
''',
        encoding="utf-8",
    )
    patch_pth(runtime_dir)

    icon_src = ROOT / "assets" / "AppIcon.ico"
    icon_dest = internal / "AppIcon.ico"
    if icon_src.is_file():
        shutil.copy2(icon_src, icon_dest)

    # Rename & brand runtime executables so Task Manager / taskbar show ProfileHub (no pythonw.exe)
    pw_src = runtime_dir / "pythonw.exe"
    py_src = runtime_dir / "python.exe"
    rt_gui = runtime_dir / "ProfileHub.exe"
    rt_con = runtime_dir / "ProfileHubConsole.exe"
    if pw_src.is_file():
        shutil.copy2(pw_src, rt_gui)
        pw_src.unlink()
    if py_src.is_file():
        shutil.copy2(py_src, rt_con)
        py_src.unlink()
    if icon_dest.is_file():
        if rt_gui.is_file():
            brand_windows_exe(rt_gui, icon_dest, original_filename="ProfileHub.exe")
        if rt_con.is_file():
            brand_windows_exe(rt_con, icon_dest, original_filename="ProfileHubConsole.exe")
        say("đã gắn icon & tên ứng dụng ProfileHub vào runtime")

    say("chép backend + dashboard + persona library")
    app = internal / "app"
    shutil.copytree(
        ROOT / "backend" / "profilehub",
        app / "profilehub",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    dist = ROOT / "web" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("thiếu web/dist — chạy `npm run build` trong profilehub/web trước")
    shutil.copytree(dist, app / "web")

    vendor = ROOT / "vendor" / "shardx"
    if vendor.is_dir():
        shutil.copytree(
            vendor,
            app / "vendor" / "shardx",
            ignore=shutil.ignore_patterns("engine", "downloads"),
        )
        say(f"kèm thư viện persona ({len(list((app / 'vendor/shardx/fingerprints').glob('*.json')))} file)")

    if with_dev_engines:
        dev_engines = ROOT / ".dev" / "engines"
        if dev_engines.is_dir():
            say("kèm toàn bộ .dev/engines vào gói")
            shutil.copytree(dev_engines, internal / "engines")

    sys.path.insert(0, str(ROOT / "backend"))
    from profilehub.services.client_update import build_bundle

    code_version = build_bundle(ROOT / "backend" / "profilehub").version
    defaults = {"server_url": server_url.rstrip("/"), "code_version": code_version}
    (internal / "client.defaults.json").write_text(json.dumps(defaults, indent=2) + "\n", encoding="utf-8")
    (internal / "CHECK.cmd").write_text(CHECK_CMD, encoding="utf-8")
    (internal / "RUN-DEBUG.cmd").write_text(RUN_DEBUG_CMD, encoding="utf-8")
    (internal / "UNINSTALL.cmd").write_text(UNINSTALL_CMD, encoding="utf-8")
    (internal / "README-WINDOWS.txt").write_text(README_TXT, encoding="utf-8")

    test_guide = ROOT / "docs" / "HUONG_DAN_TEST_WINDOWS.md"
    if test_guide.is_file():
        shutil.copy2(test_guide, stage / "HUONG_DAN_TEST_WINDOWS.md")

    compile_win_exes(stage, icon_dest)


def make_zip(stage: Path, out: Path) -> None:
    if out.exists():
        out.unlink()
    say(f"đang nén {out.name}...")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                z.write(path, Path(STAGE_NAME) / path.relative_to(stage))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build ProfileHub Desktop Application for Windows x64")
    parser.add_argument("--server-url", default=DEFAULT_SERVER_URL)
    parser.add_argument("--with-dev-engines", action="store_true")
    parser.add_argument("--refresh-wheels", action="store_true")
    parser.add_argument("--zip-only", action="store_true")
    args = parser.parse_args(argv)

    BUILD.mkdir(parents=True, exist_ok=True)
    stage = BUILD / ARCHIVE_BASE
    if not args.zip_only:
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
        build(
            stage,
            server_url=args.server_url,
            with_dev_engines=args.with_dev_engines,
            refresh_wheels=args.refresh_wheels,
        )

    out = BUILD / f"{ARCHIVE_BASE}.zip"
    make_zip(stage, out)
    size_mb = out.stat().st_size / (1024 * 1024)
    say(f"hoàn tất {out} ({size_mb:.1f} MB)")
    icon_src = ROOT / "assets" / "AppIcon.ico"
    build_single_exe(out, BUILD / EXE_NAME, icon_src if icon_src.is_file() else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
