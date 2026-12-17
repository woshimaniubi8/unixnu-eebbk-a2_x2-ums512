// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <string.h>

namespace NativeMaliSystemPolicy {
// proc_selfname() exposes at most the kernel task-name width.  The real
// WidgetRenderer_D launch is observed as WidgetRenderer_ (the final D is
// truncated), so both the source name and its measured runtime spelling are
// listed. R7 also observed the wallpaper services opening this accelerator;
// KaleidoscopePost and CollectionsPoste are their measured task-name spellings.
// Matching remains exact for each token.
static constexpr const char *GrantProcessList =
    "backboardd,SpringBoard,WidgetRenderer_,WidgetRenderer_D,"
    "KaleidoscopePost,AegirPoster,CollectionsPoste,PhotosPosterProv,PosterBoard";

inline bool allowsProcess(const char *name)
{
    return name && (!strcmp(name, "backboardd") || !strcmp(name, "SpringBoard") ||
        !strcmp(name, "WidgetRenderer_") || !strcmp(name, "WidgetRenderer_D") ||
        !strcmp(name, "KaleidoscopePost") || !strcmp(name, "AegirPoster") ||
        !strcmp(name, "CollectionsPoste") || !strcmp(name, "PhotosPosterProv") ||
        !strcmp(name, "PosterBoard"));
}
}
