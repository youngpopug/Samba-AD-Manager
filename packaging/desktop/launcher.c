/* GUI entry point for the private Python runtime. No interpreter on PATH is required. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <wchar.h>

typedef int (__cdecl *PythonMain)(int, wchar_t **);

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR args, int show) {
    wchar_t exe[32768];
    int test = wcscmp(args, L"--self-test") == 0;
    int status = 1;
    DWORD size = GetModuleFileNameW(NULL, exe, ARRAYSIZE(exe));
    if (size && size < ARRAYSIZE(exe) &&
        SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)) {
        HMODULE dll = LoadLibraryExW(L"python314.dll", NULL,
                          LOAD_LIBRARY_SEARCH_APPLICATION_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        PythonMain run = dll ? (PythonMain)GetProcAddress(dll, "Py_Main") : NULL;
        if (run) {
            wchar_t *argv[] = {exe, L"-I", L"-B", L"-m", L"entry",
                               test ? L"--self-test" : NULL, NULL};
            status = run(test ? 6 : 5, argv);
        }
    }
    if (status && !test) {
        MessageBoxW(NULL, L"Не удалось запустить клиент. Проверьте версию Windows и переустановите SADM.",
                    L"Samba AD Manager", MB_ICONERROR | MB_OK);
    }
    return status;
}
