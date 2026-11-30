import Foundation

func check(_ condition: Bool, _ message: String) {
    if !condition {
        fputs("FAIL: \(message)\n", stderr)
        exit(1)
    }
}

@main
struct OrbitBarTestRunner {
    static func main() {
        testAboutTitleRewrite()
        testCanonicalKeys()
        testWidgetSnapshotParsing()
        testMembershipWindowClassification()
        testSnapshotStoreConcurrencyAndDeletion()
        print("OrbitBar Swift tests passed (5 groups).")
    }

    private static func testAboutTitleRewrite() {
        check(
            OrbitMeta.rewriteAboutTitleIfNeeded("About CodexBar (v0.84.1)")
                == "About OrbitBar v\(OrbitMeta.version) · CodexBar v0.84.1",
            "English About title with version"
        )
        check(
            OrbitMeta.rewriteAboutTitleIfNeeded("关于 CodexBar")
                == "关于 OrbitBar v\(OrbitMeta.version) · CodexBar",
            "Chinese About title without version"
        )
        check(
            OrbitMeta.rewriteAboutTitleIfNeeded("About OrbitBar v0.1.0 · CodexBar") == nil,
            "Already rewritten About title should be skipped"
        )
        check(
            OrbitMeta.rewriteAboutTitleIfNeeded("Preferences...") == nil,
            "Unrelated menu item should be untouched"
        )
    }

    private static func testCanonicalKeys() {
        check(QuotaSnapshotStore.canonicalKey(forTitle: "Claude Pro") == "claude", "claude key")
        check(QuotaSnapshotStore.canonicalKey(forTitle: "Google Gemini") == "antigravity", "gemini key")
        check(QuotaSnapshotStore.canonicalKey(forTitle: "智谱 GLM") == "glm", "glm key")
    }

    private static func testWidgetSnapshotParsing() {
        let obj: [String: Any] = [
            "entries": [
                [
                    "provider": "claude",
                    "primary": ["usedPercent": 25.0, "windowMinutes": 10080, "title": "Weekly"],
                    "secondary": ["usedPercent": 60.0, "windowMinutes": 300, "title": "5h"],
                    "tertiary": ["usedPercent": 99.0, "windowMinutes": 300, "isSyntheticPlaceholder": true],
                ],
                [
                    "provider": ["rawValue": "openai"],
                    "primary": ["usedPercent": 10.0, "windowMinutes": 43200, "title": "Monthly"],
                ],
            ]
        ]
        let parsed = QuotaSnapshotStore.parseWidgetSnapshot(obj)
        check(parsed["claude"]?.weeklyPct == 75.0, "claude weekly remaining")
        check(parsed["claude"]?.shortPct == 40.0, "claude 5h remaining (synthetic ignored)")
        check(parsed["codex"]?.weeklyPct == 90.0, "codex monthly remaining")
        check(parsed["codex"]?.shortPct == nil, "codex single window has no short ring")
    }

    private static func testMembershipWindowClassification() {
        let accounts: [String: [String: Any]] = [
            "cl": [
                "service": "Claude",
                "p": [
                    [
                        "name": "Pro",
                        "w": [
                            ["15天", 82.0],
                            ["5小时", 65.0],
                        ],
                    ]
                ],
            ],
            "gl": [
                "service": "GLM",
                "p": [
                    [
                        "name": "Plan",
                        "w": [
                            ["30 days", 90.0],
                            ["45d", 55.0],
                        ],
                    ]
                ],
            ],
            "ki": [
                "service": "Kimi",
                "p": [
                    [
                        "name": "Code",
                        "w": [
                            ["7d", 70.0],
                            ["5h", 40.0],
                        ],
                    ]
                ],
            ],
        ]
        let parsed = QuotaSnapshotStore.parseMembershipAccounts(accounts)
        check(parsed["claude"]?.weeklyPct == 82.0, "15天 must map to outer weekly ring, not 5h")
        check(parsed["claude"]?.shortPct == 65.0, "5小时 must map to inner short ring")
        check(parsed["glm"]?.shortPct == nil, "30 days / 45d must not be treated as short window")
        check(parsed["glm"]?.weeklyPct != nil, "GLM should keep outer window")
        check(parsed["kimi"]?.weeklyPct == 70.0 && parsed["kimi"]?.shortPct == 40.0, "7d + 5h mapping")
    }

    private static func testSnapshotStoreConcurrencyAndDeletion() {
        let fm = FileManager.default
        let tmpDir = fm.temporaryDirectory.appendingPathComponent("orbitbar-test-\(UUID().uuidString)", isDirectory: true)
        try! fm.createDirectory(at: tmpDir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: tmpDir) }

        let fileURL = tmpDir.appendingPathComponent("widget-snapshot.json")
        let makeJSON: (Double) -> Data = { used in
            let payload: [String: Any] = [
                "entries": [
                    [
                        "provider": "claude",
                        "primary": ["usedPercent": used, "windowMinutes": 10080, "title": "Weekly"],
                        "secondary": ["usedPercent": 20.0, "windowMinutes": 300, "title": "5h"],
                    ]
                ]
            ]
            return try! JSONSerialization.data(withJSONObject: payload)
        }
        try! makeJSON(30.0).write(to: fileURL)

        let store = QuotaSnapshotStore(
            sources: [QuotaSnapshotStore.SourceFile(url: fileURL, kind: .widgetSnapshot)],
            watchDirectories: false
        )
        check(store.ringData(forTitle: "Claude")?.weeklyPct == 70.0, "initial load")

        let group = DispatchGroup()
        let queue = DispatchQueue(label: "orbitbar.test.concurrent", attributes: .concurrent)
        for i in 0..<40 {
            group.enter()
            queue.async {
                if i % 2 == 0 {
                    _ = store.reloadIfNeeded(force: true)
                } else {
                    _ = store.ringData(forTitle: "Claude")
                    _ = store.statusBarRingData(selectedTitle: "Claude")
                }
                group.leave()
            }
        }
        group.wait()

        // Deletion must invalidate cached entries
        try! fm.removeItem(at: fileURL)
        let changed = store.reloadIfNeeded(force: false)
        check(changed, "file deletion must report change")
        check(store.ringData(forTitle: "Claude") == nil, "file deletion must clear stale cache")
    }
}
