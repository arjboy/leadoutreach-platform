/*
 * LeadOutreach engine updater (Windows console program).
 *
 * Replaces the WhatsApp engine files in an INSTALLED LeadOutreach (<app>\engine\wa_engine\) with versions that fix
 * "WhatsApp did not accept the WhatsApp Web version number" by themselves. Keeps *.bak-<timestamp> backups, never
 * touches user data (the data folder, leads, accounts, WhatsApp login), refuses to run while LeadOutreach is open.
 *
 *   LeadOutreach-Engine-Update.exe [--app <folder>] [--yes]
 *
 * Exit codes: 0 updated, 1 app folder not found / cancelled, 2 app is running, 3 write/verify failed.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shlobj.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#include <wchar.h>
#include "payload.h"

static int g_yes = 0;

static void say(const wchar_t *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  vfwprintf(stdout, fmt, ap);
  va_end(ap);
  fflush(stdout);
}

static void pause_if_interactive(void) {
  if (g_yes) return;
  say(L"\nPress Enter to close...");
  getwchar();
}

static int exists(const wchar_t *p) { return GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES; }

static int is_app_dir(const wchar_t *dir) {
  wchar_t p[MAX_PATH * 2];
  if (!dir || !dir[0]) return 0;
  _snwprintf(p, MAX_PATH * 2, L"%ls\\engine\\wa_engine\\bridge.js", dir);
  p[MAX_PATH * 2 - 1] = 0;
  return exists(p);
}

/* looks for "LeadOutreach*" folders directly inside `root` (depth 1), then inside root's subfolders (depth 2) */
static int scan(const wchar_t *root, int depth, wchar_t *out, size_t outn) {
  wchar_t pat[MAX_PATH * 2];
  WIN32_FIND_DATAW fd;
  HANDLE h;
  if (!root || !root[0] || !exists(root)) return 0;
  _snwprintf(pat, MAX_PATH * 2, L"%ls\\*", root);
  pat[MAX_PATH * 2 - 1] = 0;
  h = FindFirstFileW(pat, &fd);
  if (h == INVALID_HANDLE_VALUE) return 0;
  do {
    wchar_t sub[MAX_PATH * 2];
    if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) continue;
    if (!wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L"..")) continue;
    _snwprintf(sub, MAX_PATH * 2, L"%ls\\%ls", root, fd.cFileName);
    sub[MAX_PATH * 2 - 1] = 0;
    if (_wcsnicmp(fd.cFileName, L"LeadOutreach", 12) == 0 && is_app_dir(sub)) {
      wcsncpy(out, sub, outn - 1); out[outn - 1] = 0;
      FindClose(h);
      return 1;
    }
    if (depth > 1 && scan(sub, depth - 1, out, outn)) { FindClose(h); return 1; }
  } while (FindNextFileW(h, &fd));
  FindClose(h);
  return 0;
}

static int pick_folder(wchar_t *out, size_t outn) {
  BROWSEINFOW bi;
  LPITEMIDLIST pidl;
  wchar_t disp[MAX_PATH];
  memset(&bi, 0, sizeof bi);
  bi.pszDisplayName = disp;
  bi.lpszTitle = L"Select your LeadOutreach folder (the one that contains LeadOutreach.exe and an 'engine' folder)";
  bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE;
  CoInitialize(NULL);
  pidl = SHBrowseForFolderW(&bi);
  if (!pidl) return 0;
  {
    wchar_t p[MAX_PATH];
    int ok = SHGetPathFromIDListW(pidl, p);
    CoTaskMemFree(pidl);
    if (!ok) return 0;
    wcsncpy(out, p, outn - 1); out[outn - 1] = 0;
  }
  return 1;
}

static int find_app(const wchar_t *given, wchar_t *out, size_t outn) {
  wchar_t exe[MAX_PATH * 2], tmp[MAX_PATH * 2], base[MAX_PATH];
  int i;
  if (given && given[0]) {
    if (is_app_dir(given)) { wcsncpy(out, given, outn - 1); out[outn - 1] = 0; return 1; }
    say(L"That folder does not contain engine\\wa_engine\\bridge.js: %ls\n", given);
    return 0;
  }
  /* 1. next to this program (user copied the updater into the app folder) */
  if (GetModuleFileNameW(NULL, exe, MAX_PATH * 2)) {
    wchar_t *s = wcsrchr(exe, L'\\');
    if (s) { *s = 0; if (is_app_dir(exe)) { wcsncpy(out, exe, outn - 1); out[outn - 1] = 0; return 1; } }
  }
  /* 2. default install locations */
  {
    static const wchar_t *envs[] = { L"LOCALAPPDATA", L"ProgramFiles", L"ProgramFiles(x86)" };
    for (i = 0; i < 3; i++) {
      DWORD n = GetEnvironmentVariableW(envs[i], base, MAX_PATH);
      if (!n || n >= MAX_PATH) continue;
      _snwprintf(tmp, MAX_PATH * 2, L"%ls\\LeadOutreach", base);
      if (is_app_dir(tmp)) { wcsncpy(out, tmp, outn - 1); out[outn - 1] = 0; return 1; }
      _snwprintf(tmp, MAX_PATH * 2, L"%ls\\Programs\\LeadOutreach", base);
      if (is_app_dir(tmp)) { wcsncpy(out, tmp, outn - 1); out[outn - 1] = 0; return 1; }
    }
  }
  /* 3. portable copies in the usual user folders (2 levels deep) */
  {
    static const int csidl[] = { CSIDL_DESKTOP, CSIDL_PERSONAL, CSIDL_LOCAL_APPDATA, CSIDL_PROFILE };
    for (i = 0; i < 4; i++) {
      if (SUCCEEDED(SHGetFolderPathW(NULL, csidl[i], NULL, 0, base)) && scan(base, 2, out, outn)) return 1;
    }
    if (SUCCEEDED(SHGetFolderPathW(NULL, CSIDL_PROFILE, NULL, 0, base))) {
      _snwprintf(tmp, MAX_PATH * 2, L"%ls\\Downloads", base);
      if (scan(tmp, 2, out, outn)) return 1;
    }
  }
  /* 4. ask */
  if (!g_yes) {
    say(L"Could not find LeadOutreach automatically. Choose its folder in the window that opens...\n");
    while (pick_folder(tmp, MAX_PATH * 2)) {
      if (is_app_dir(tmp)) { wcsncpy(out, tmp, outn - 1); out[outn - 1] = 0; return 1; }
      MessageBoxW(NULL, L"That folder does not contain engine\\wa_engine\\bridge.js.\nPick the folder that holds LeadOutreach.exe.",
                  L"LeadOutreach update", MB_OK | MB_ICONWARNING);
    }
  }
  return 0;
}

static int app_running(void) {
  PROCESSENTRY32W pe;
  HANDLE s = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
  int found = 0;
  if (s == INVALID_HANDLE_VALUE) return 0;
  pe.dwSize = sizeof pe;
  if (Process32FirstW(s, &pe)) {
    do {
      if (_wcsnicmp(pe.szExeFile, L"LeadOutreach", 12) == 0 && _wcsnicmp(pe.szExeFile, L"LeadOutreach-Engine-Update", 26) != 0) { found = 1; break; }
    } while (Process32NextW(s, &pe));
  }
  CloseHandle(s);
  return found;
}

static int write_all(const wchar_t *path, const unsigned char *data, size_t len) {
  HANDLE h = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
  DWORD wrote = 0;
  int ok;
  if (h == INVALID_HANDLE_VALUE) return 0;
  ok = WriteFile(h, data, (DWORD)len, &wrote, NULL) && wrote == len && FlushFileBuffers(h);
  CloseHandle(h);
  return ok;
}

static int verify(const wchar_t *path, const unsigned char *data, size_t len) {
  HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
  unsigned char *buf;
  DWORD got = 0;
  int ok = 0;
  if (h == INVALID_HANDLE_VALUE) return 0;
  if (GetFileSize(h, NULL) == len && (buf = (unsigned char *)malloc(len ? len : 1)) != NULL) {
    ok = ReadFile(h, buf, (DWORD)len, &got, NULL) && got == len && memcmp(buf, data, len) == 0;
    free(buf);
  }
  CloseHandle(h);
  return ok;
}

int wmain(int argc, wchar_t **argv) {
  wchar_t app[MAX_PATH * 2] = L"", given[MAX_PATH * 2] = L"", dest[MAX_PATH * 2], path[MAX_PATH * 2], tmp[MAX_PATH * 2], bak[MAX_PATH * 2];
  SYSTEMTIME st;
  int i;

  for (i = 1; i < argc; i++) {
    if (!wcscmp(argv[i], L"--yes") || !wcscmp(argv[i], L"-y")) g_yes = 1;
    else if (!wcscmp(argv[i], L"--app") && i + 1 < argc) { wcsncpy(given, argv[++i], MAX_PATH * 2 - 1); }
  }

  say(L"LeadOutreach engine update\n==========================\n");
  say(L"Fixes: \"WhatsApp did not accept the WhatsApp Web version number\" (fixed automatically from now on).\n\n");

  if (!find_app(given, app, MAX_PATH * 2)) {
    say(L"Cancelled: no LeadOutreach folder selected. Nothing was changed.\n");
    pause_if_interactive();
    return 1;
  }
  say(L"LeadOutreach folder: %ls\n", app);

  while (app_running()) {
    say(L"\nLeadOutreach is running. Close it completely (also check the system tray), then press Enter to continue (or close this window to cancel).\n");
    if (g_yes) return 2;
    getwchar();
  }

  _snwprintf(dest, MAX_PATH * 2, L"%ls\\engine\\wa_engine", app);
  GetLocalTime(&st);
  for (i = 0; i < EMBEDDED_COUNT; i++) {
    wchar_t name[64];
    MultiByteToWideChar(CP_UTF8, 0, EMBEDDED[i].name, -1, name, 64);
    _snwprintf(path, MAX_PATH * 2, L"%ls\\%ls", dest, name);
    _snwprintf(tmp, MAX_PATH * 2, L"%ls\\%ls.update-tmp", dest, name);
    _snwprintf(bak, MAX_PATH * 2, L"%ls\\%ls.bak-%04d%02d%02d-%02d%02d%02d", dest, name, st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
    if (exists(path) && !CopyFileW(path, bak, FALSE)) {
      say(L"  FAILED  could not back up %ls (error %lu). Nothing else was changed for this file.\n", name, GetLastError());
      pause_if_interactive();
      return 3;
    }
    if (!write_all(tmp, EMBEDDED[i].data, EMBEDDED[i].len) || !MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
      say(L"  FAILED  could not write %ls (error %lu). Close anything using the folder and run again.\n", name, GetLastError());
      DeleteFileW(tmp);
      pause_if_interactive();
      return 3;
    }
    if (!verify(path, EMBEDDED[i].data, EMBEDDED[i].len)) {
      say(L"  FAILED  %ls did not verify after writing. Restore it from the .bak file next to it.\n", name);
      pause_if_interactive();
      return 3;
    }
    say(L"  updated  %ls\n", name);
  }

  say(L"\nDone. Start LeadOutreach, open WhatsApp, and press \"Link / reconnect\" on your account.\n");
  say(L"If WhatsApp rejects the version number again, the app now fixes it by itself.\n");
  say(L"Backups of the old files are next to them (*.bak-<timestamp>). Your data was not touched.\n");
  pause_if_interactive();
  return 0;
}
