#include <assert.h>
#include <string.h>
#include "../../drivers/SprdPlatform/mali/NativeMaliSystemPolicy.h"

int main()
{
    using NativeMaliSystemPolicy::allowsProcess;
    assert(allowsProcess("backboardd"));
    assert(allowsProcess("SpringBoard"));
    assert(allowsProcess("WidgetRenderer_"));
    assert(allowsProcess("WidgetRenderer_D"));
    assert(allowsProcess("KaleidoscopePost"));
    assert(allowsProcess("AegirPoster"));
    assert(allowsProcess("CollectionsPoste"));
    assert(allowsProcess("PhotosPosterProv"));
    assert(allowsProcess("PosterBoard"));
    assert(!allowsProcess("PosterBoardTest"));
    assert(!allowsProcess("KaleidoscopePos"));
    assert(!allowsProcess("backboard"));
    assert(!allowsProcess("backboardd-helper"));
    assert(!allowsProcess("SpringBoardTest"));
    assert(!allowsProcess("launchd"));
    assert(!allowsProcess(""));
    assert(!allowsProcess(nullptr));
    assert(strcmp(NativeMaliSystemPolicy::GrantProcessList,
        "backboardd,SpringBoard,WidgetRenderer_,WidgetRenderer_D,"
        "KaleidoscopePost,AegirPoster,CollectionsPoste,PhotosPosterProv,PosterBoard") == 0);
}
