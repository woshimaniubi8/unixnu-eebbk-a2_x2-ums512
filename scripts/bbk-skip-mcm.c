// BBK A2 experiment: skip per-bundle MCM code-signing-map writes and the
// optional LaunchServices localization prewarm during database seeding.
// Interposed into lsd only through its launchd EnvironmentVariables entry.
#include <stddef.h>
#include <objc/objc.h>
#include <objc/runtime.h>
#include <objc/message.h>
#include <mach-o/dyld.h>
#include <dlfcn.h>
#include <spawn.h>
#include <stdio.h>
#include <unistd.h>

// M335: runningboardd never gets exec'd by launchd on the boots that stall, so
// SpringBoard's bootstrap lookup for com.apple.runningboard has no provider.
// Start it from this interposer, which launchd loads into lsd early: the daemon
// then checks in for its own MachServices and can serve the lookup.
extern char **environ;

static void
bbk_spawn_runningboardd(void)
{
    static int done;
    if (done) return;
    done = 1;
    pid_t pid = 0;
    char *argv[] = { (char *)"/usr/libexec/runningboardd", NULL };
    int rc = posix_spawn(&pid, "/usr/libexec/runningboardd", NULL, NULL, argv, environ);
    fprintf(stderr, "bbk: spawn runningboardd rc=%d pid=%d\n", rc, (int)pid);
}

__attribute__((constructor))
static void
bbk_early_bringup(void)
{
    bbk_spawn_runningboardd();
}

// The exact prototype is intentionally not depended upon: ARM64's calling
// convention lets us accept the leading arguments and return success without
// touching the MCM database.  The original symbol is resolved by dyld.
extern int container_set_code_signing_info_for_identifier(void *identifier, void *info);
extern int container_recreate_structure(void *container, void *options);
extern void *container_query_get_single_result(void *query, void *error);

static void *
bbk_skip_container_query(void *query, void *error)
{
    (void)query; (void)error;
    return NULL;
}

static int
bbk_skip_container_recreate(void *container, void *options)
{
    (void)container; (void)options;
    return 0;
}

static int
bbk_skip_mcm_write(void *identifier, void *info)
{
    (void)identifier;
    (void)info;
    return 0;
}

typedef struct {
    const void *replacee;
    const void *replacement;
} bbk_interpose_entry;

__attribute__((used, section("__DATA,__interpose")))
static const bbk_interpose_entry bbk_interposers[] = {
    {
        .replacee = (const void *)&container_set_code_signing_info_for_identifier,
        .replacement = (const void *)&bbk_skip_mcm_write,
    },
    {
        .replacee = (const void *)&container_recreate_structure,
        .replacement = (const void *)&bbk_skip_container_recreate,
    },
    {
        .replacee = (const void *)&container_query_get_single_result,
        .replacement = (const void *)&bbk_skip_container_query,
    },
};

// m324 showed the next expensive phase is localization prewarming for every
// app extension.  It only warms optional strings content and is not required to
// construct the LS database, so make that method a no-op during this boot.
static void
bbk_skip_localization_prewarm(id self, SEL _cmd, void *bundle, void *localizations)
{
    (void)self; (void)_cmd; (void)bundle; (void)localizations;
}

static int bbk_prewarm_swizzled;
static int bbk_validation_swizzled;
static int bbk_empty_scan_swizzled;
static int bbk_empty_entry_swizzled;

// Force every scanned bundle to produce no record.  If LS still cannot finish,
// the stall is in initialization rather than in any particular container call.
static void *
bbk_return_empty_bundle_entry(id self, SEL _cmd, void *bundle, void *container, void *persona, void *error)
{
    (void)self; (void)_cmd; (void)bundle; (void)container; (void)persona; (void)error;
    return NULL;
}

static void
bbk_install_empty_bundle_entry(void)
{
    if (bbk_empty_entry_swizzled) return;
    Class cls = objc_getClass("MILaunchServicesDatabaseGatherer");
    if (!cls) return;
    SEL sel = sel_registerName("entryForBundle:inContainer:forPersona:withError:");
    Method method = class_getClassMethod(cls, sel);
    if (!method) return;
    method_setImplementation(method, (IMP)bbk_return_empty_bundle_entry);
    bbk_empty_entry_swizzled = 1;
}

// Diagnostic: return an empty scan result instead of walking every bundle.
// This distinguishes "LS cannot initialize" from "LS is slow on this content".
static void *
bbk_return_empty_scan(id self, SEL _cmd, void *error)
{
    (void)self; (void)_cmd; (void)error;
    Class set_class = objc_getClass("NSSet");
    if (!set_class) return NULL;
    /* The SDK declares objc_msgSend with an empty prototype, so casting it is a
     * type error; resolve it by name and call through a typed pointer. */
    typedef void *(*bbk_send_fn)(void *, SEL);
    bbk_send_fn send = (bbk_send_fn)dlsym(RTLD_DEFAULT, "objc_msgSend");
    if (!send) return NULL;
    return send(set_class, sel_registerName("set"));
}

static void
bbk_install_empty_scan(void)
{
    if (bbk_empty_scan_swizzled) return;
    Class cls = objc_getClass("MIFilesystemScanner");
    if (!cls) return;
    SEL sel = sel_registerName("performScanWithError:");
    Method method = class_getInstanceMethod(cls, sel);
    if (!method) return;
    method_setImplementation(method, (IMP)bbk_return_empty_scan);
    bbk_empty_scan_swizzled = 1;
}

// Signature validation is performed for every bundle during the offline LS
// scan.  amfi_get_out_of_my_way=1 is already used by this bring-up image; skip
// the redundant MIS validation round-trip while constructing the LS database.
static BOOL
bbk_skip_signature_validation(id self, SEL _cmd, void *error)
{
    (void)self; (void)_cmd; (void)error;
    return YES;
}

static void
bbk_install_prewarm_skip(void)
{
    if (bbk_prewarm_swizzled) return;
    Class cls = objc_getClass("_LSStringsFileContent");
    if (!cls) return;
    SEL sel = sel_registerName("prewarmAllLocalizationsWithBundle:forLocalizations:");
    Method method = class_getInstanceMethod(cls, sel);
    if (!method) return;
    method_setImplementation(method, (IMP)bbk_skip_localization_prewarm);
    bbk_prewarm_swizzled = 1;
}

static void
bbk_install_validation_skip(void)
{
    if (bbk_validation_swizzled) return;
    Class cls = objc_getClass("MICodeSigningVerifier");
    if (!cls) return;
    SEL sel = sel_registerName("performValidationWithError:");
    Method method = class_getInstanceMethod(cls, sel);
    if (!method) return;
    method_setImplementation(method, (IMP)bbk_skip_signature_validation);
    bbk_validation_swizzled = 1;
}

static void
bbk_on_image_add(const struct mach_header *mh, intptr_t slide)
{
    (void)mh; (void)slide;
    bbk_install_prewarm_skip();
    bbk_install_validation_skip();
    bbk_install_empty_scan();
    bbk_install_empty_bundle_entry();
}

__attribute__((constructor))
static void
bbk_skip_mcm_init(void)
{
    bbk_install_prewarm_skip();
    bbk_install_validation_skip();
    bbk_install_empty_scan();
    bbk_install_empty_bundle_entry();
    _dyld_register_func_for_add_image(bbk_on_image_add);
}
