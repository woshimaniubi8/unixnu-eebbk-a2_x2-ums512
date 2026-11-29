// BBK A2 experiment: skip per-bundle MCM code-signing-map writes during LS seeding.
// Interposed into lsd only through its launchd EnvironmentVariables entry.
#include <stddef.h>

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
