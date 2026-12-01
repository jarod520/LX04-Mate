#include <dlfcn.h>
#include <stdio.h>

int main(void) {
    void *library = dlopen("/system/lib/libvpm.so", RTLD_NOW | RTLD_LOCAL);
    if (!library) {
        fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    const char *const required[] = {
        "vpm_init", "vpm_process", "vpm_start", "vpm_stop", "vpm_release"
    };
    for (unsigned i = 0; i < sizeof(required) / sizeof(required[0]); ++i) {
        if (!dlsym(library, required[i])) {
            fprintf(stderr, "missing %s\n", required[i]);
            dlclose(library);
            return 1;
        }
    }
    puts("VPM loaded and five lifecycle symbols resolved");
    return dlclose(library) != 0;
}
