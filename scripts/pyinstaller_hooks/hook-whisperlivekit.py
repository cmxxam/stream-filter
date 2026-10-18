from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = collect_all(
    "whisperlivekit",
    exclude_datas=[
        ".mimosa/**",
        "**/.mimosa/**",
        ".scratch/**",
        "**/.scratch/**",
        ".git/**",
        "**/.git/**",
    ],
)
