// BBK A2 experiment: skip per-bundle MCM code-signing-map writes and the
// synchronous per-bundle data-container creation during LS seeding.
// Interposed into lsd only through its launchd EnvironmentVariables entry.
#include <stddef.h>
#include <objc/objc.h>
#include <objc/runtime.h>
#include <mach-o/dyld.h>

// The exact prototype is intentionally not depended upon: ARM64's calling
// convention lets us accept the leading arguments and return success without
// touching the MCM database.  The original symbol is resolved by dyld.
extern int container_set_code_signing_info_for_identifier(void *identifier, void *info);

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
};

// m322 showed that, after the MCM write is skipped, the next synchronous wait
// is +[MILaunchServicesDatabaseGatherer
// _createDataContainerAndSetDataProtectionForBundle:forPersona:error:].
// Return success without creating the container so the LS scan can proceed.
static BOOL
bbk_skip_data_container_creation(id self, SEL _cmd, void *bundle, void *persona, void *error)
{
    (void)self; (void)_cmd; (void)bundle; (void)persona; (void)error;
    return YES;
}

static int bbk_data_container_swizzled;

static void
bbk_install_data_container_skip(void)
{
    if (bbk_data_container_swizzled) return;
    Class cls = objc_getClass("MILaunchServicesDatabaseGatherer");
    if (!cls) return;
    SEL sel = sel_registerName("_createDataContainerAndSetDataProtectionForBundle:forPersona:error:");
    Method method = class_getClassMethod(cls, sel);
    if (!method) return;
    method_setImplementation(method, (IMP)bbk_skip_data_container_creation);
    bbk_data_container_swizzled = 1;
}

static void
bbk_on_image_add(const struct mach_header *mh, intptr_t slide)
{
    (void)mh; (void)slide;
    bbk_install_data_container_skip();
}

__attribute__((constructor))
static void
bbk_skip_mcm_init(void)
{
    bbk_install_data_container_skip();
    _dyld_register_func_for_add_image(bbk_on_image_add);
}
