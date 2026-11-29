// BBK A2 experiment: skip per-bundle MCM code-signing-map writes and the
// optional LaunchServices localization prewarm during database seeding.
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

// m324 showed the next expensive phase is localization prewarming for every
// app extension.  It only warms optional strings content and is not required to
// construct the LS database, so make that method a no-op during this boot.
static void
bbk_skip_localization_prewarm(id self, SEL _cmd, void *bundle, void *localizations)
{
    (void)self; (void)_cmd; (void)bundle; (void)localizations;
}

static int bbk_prewarm_swizzled;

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
bbk_on_image_add(const struct mach_header *mh, intptr_t slide)
{
    (void)mh; (void)slide;
    bbk_install_prewarm_skip();
}

__attribute__((constructor))
static void
bbk_skip_mcm_init(void)
{
    bbk_install_prewarm_skip();
    _dyld_register_func_for_add_image(bbk_on_image_add);
}
