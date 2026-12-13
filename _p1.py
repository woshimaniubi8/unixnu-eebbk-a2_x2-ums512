p=r"patches\xnu\bbk-a2-late-data-remount.patch"
lines=open(p,encoding="utf-8").read().splitlines(); out=[]; a=b=False
for l in lines:
    out.append(l)
    if (not a) and 'SetupFinishedAllSteps' in l:
        out.append('+\t"<key>PrivacyPresented</key><true/>"'); out.append('+\t"<key>PrivacyContentVersion</key><integer>999</integer>"'); a=True
    if (not b) and '"/private/var/root/Library/Preferences/com.apple.purplebuddy.plist",' in l:
        out.append('+\t\t"/private/var/mobile/Library/Preferences/com.apple.purplebuddy.notbackedup.plist",'); b=True
open(p,"w",encoding="utf-8",newline="\n").write("\n".join(out)+"\n")
print("priv",a,b)
