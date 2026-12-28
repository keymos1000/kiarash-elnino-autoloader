from pathlib import Path
import os
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "third_party/ps5-webkit-remote-loader/installer/common"

HARNESS = r'''
#include <assert.h>
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "app_installer.h"

static const char *root;
static int initialized, terminated, installed;
static int init_error, install_error;

static const char *mapped(const char *path, char *out) {
    if (strcmp(path, "/user") && strncmp(path, "/user/", 6))
        return path;
    snprintf(out, 2048, "%s%s", root, path);
    return out;
}

FILE *__real_fopen(const char *, const char *);
int __real_stat(const char *, struct stat *);
int __real_mkdir(const char *, mode_t);

FILE *__wrap_fopen(const char *p, const char *m) {
    char b[2048];
    return __real_fopen(mapped(p, b), m);
}

int __wrap_stat(const char *p, struct stat *s) {
    char b[2048];
    return __real_stat(mapped(p, b), s);
}

int __wrap_mkdir(const char *p, mode_t m) {
    char b[2048];
    return __real_mkdir(mapped(p, b), m);
}

int kernel_dynlib_handle(int pid, const char *name, uint32_t *handle) {
    (void)pid; (void)name; (void)handle;
    return -1;
}

void *kernel_dynlib_resolve(int pid, uint32_t handle, const char *nid) {
    (void)pid; (void)handle; (void)nid;
    return NULL;
}

int sceAppInstUtilInitialize(void) {
    initialized++;
    return init_error;
}

int sceAppInstUtilTerminate(void) {
    terminated++;
    return 0;
}

int sceAppInstUtilAppInstallAll(void *arg) {
    (void)arg;
    installed++;
    return install_error;
}

void installer_log(const char *fmt, ...) {
    (void)fmt;
}

void installer_notify(const char *fmt, ...) {
    (void)fmt;
}

static void write_file(const char *path, const char *value) {
    FILE *f = fopen(path, "wb");
    assert(f);
    assert(fwrite(value, 1, strlen(value), f) == strlen(value));
    assert(fclose(f) == 0);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    root = argv[1];

    const char *pic0 =
        "/user/appmeta/ELNA00001/pic0.dds";
    const char *pic1 =
        "/user/appmeta/ELNA00001/pic1.dds";

    /* First installation: all four assets must be written. */
    assert(installer_install_app_if_needed() == 0);
    assert(initialized == 1);
    assert(terminated == 1);
    assert(installed == 1);

    /* Second run: unchanged assets must not trigger installation. */
    assert(installer_install_app_if_needed() == 0);
    assert(installed == 1);
    assert(initialized == 1);

    /* A damaged DDS must trigger a repair. */
    write_file(pic0, "damaged");
    assert(installer_install_app_if_needed() == 0);
    assert(installed == 2);
    assert(initialized == 2);
    assert(terminated == 2);

    /* A damaged second DDS must also trigger a repair. */
    write_file(pic1, "damaged");
    assert(installer_install_app_if_needed() == 0);
    assert(installed == 3);

    /* Initialization failure must be reported. */
    write_file(pic0, "damaged");
    init_error = -1;
    assert(installer_install_app_if_needed() == -1);
    assert(installed == 3);

    /* Restore service and verify the damaged artwork is repaired. */
    init_error = 0;
    assert(installer_install_app_if_needed() == 0);
    assert(installed == 4);

    puts("Khune Bazi installer behavior passed.");
    return 0;
}
'''

def main():
    compiler = shutil.which("clang") or shutil.which("gcc")
    if not compiler:
        raise SystemExit("No native C compiler found.")

    with tempfile.TemporaryDirectory(prefix="khune-bazi-test-") as tmp:
        work = Path(tmp)
        (work / "ps5").mkdir()

        (work / "ps5/kernel.h").write_text(
            "#pragma once\n"
            "#include <stdint.h>\n"
            "int kernel_dynlib_handle(int, const char *, uint32_t *);\n"
            "void *kernel_dynlib_resolve(int, uint32_t, const char *);\n"
        )

        (work / "installer_config.h").write_text(
            '#pragma once\n'
            '#define INSTALLER_APP_NAME "Khune Bazi"\n'
            '#define INSTALLER_TITLE_ID "ELNA00001"\n'
            '#define INSTALLER_LOG_PREFIX "[KHUNE BAZI]"\n'
            '#define INSTALLER_PARAM_JSON "assets/param.json"\n'
            '#define INSTALLER_ICON0_PNG "assets/icon0.png"\n'
            '#define INSTALLER_PIC0_DDS "assets/pic0.dds"\n'
            '#define INSTALLER_PIC1_DDS "assets/pic1.dds"\n'
        )

        (work / "test.c").write_text(HARNESS)
        tree = work / "user-tree"
        tree.mkdir()

        command = [
            compiler, "-std=gnu11", "-D_GNU_SOURCE",
            "-Wall", "-Wextra", "-Werror",
            "-I" + str(work),
            "-I" + str(ROOT / "include"),
            "-I" + str(COMMON),
            str(work / "test.c"),
            str(ROOT / "src/khune_bazi_installer.c"),
            "-Wl,--wrap=fopen",
            "-Wl,--wrap=stat",
            "-Wl,--wrap=mkdir",
            "-o", str(work / "test")
        ]

        subprocess.run(command, cwd=ROOT, check=True)

        result = subprocess.run(
            [str(work / "test"), str(tree)],
            cwd=ROOT, capture_output=True, text=True
        )

        if result.returncode:
            raise SystemExit(result.stdout + result.stderr)

        base = tree / "user"
        targets = {
            base / "app/ELNA00001/sce_sys/param.json":
                ROOT / "assets/param.json",
            base / "app/ELNA00001/sce_sys/icon0.png":
                ROOT / "assets/icon0.png",
            base / "appmeta/ELNA00001/pic0.dds":
                ROOT / "assets/pic0.dds",
            base / "appmeta/ELNA00001/pic1.dds":
                ROOT / "assets/pic1.dds",
        }

        for target, source in targets.items():
            assert target.exists(), f"Missing installed file: {target}"
            assert target.read_bytes() == source.read_bytes(), (
                f"Content mismatch: {target}"
            )
            print(f"PASS: {target.relative_to(tree)}")

        print(result.stdout.strip())
        print("ALL KHUNE BAZI INSTALLER TESTS PASSED")

if __name__ == "__main__":
    main()
