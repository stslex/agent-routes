#if DEBUG
import Foundation
import CryptoKit

enum DemoFixtures {
    static func seed(home: URL) throws {
        let files = FileManager.default
        let config = home.appending(path: ".config/agent-routes/config.json")
        if files.fileExists(atPath: config.path) {
            // Only refresh byte-for-byte untouched old demo catalogs.
            // Even a single edit, including an engine re-save, belongs to the user.
            let stock = [
                "52b89365e85b7f17e21891f30193690b82ab4c2fb57a706125d309ba0e9f373e",
                "db6ef9db5c790850b0c5f6056e47abba85fffd96b7740cdac0dba7b97ec8b6d3"
            ]
            let bytes = try Data(contentsOf: config)
            if stock.contains(SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined()) {
                try Data(catalog.utf8).write(to: config, options: .atomic)
            }
            return
        }
        try files.createDirectory(at: config.deletingLastPathComponent(), withIntermediateDirectories: true)

        // Write the catalog last. A retry can finish an interrupted first launch.
        let runs = home.appending(path: ".local/state/agent-routes/runs")
        let samples = [
            ("mixed", "Mixed", "hermes", "Hermes", "review", "TrailNotes"),
            ("neon", "Neon", "agy", "Neon", "investigate", "CityGuide"),
            ("hermes", "Hermes", "hermes", "Hermes", "implement", "WeatherKit"),
            ("mixed", "Mixed", "codex", "Codex", "implement", "TrailNotes")
        ]
        for i in 0..<77 {
            let run = runs.appending(path: String(format: "%016x", i + 1))
            let worker = run.appending(path: "1")
            try files.createDirectory(at: worker, withIntermediateDirectories: true)
            let (route, title, kind, name, phase, project) = samples[i % samples.count]
            let state = i % 9 == 1 ? "failed" : i % 13 == 3 ? "cancelled" : "completed"
            let time = 1_798_000_000 - i * 1_200
            func write(_ value: [String: Any], to file: URL) throws {
                guard !files.fileExists(atPath: file.path) else { return }
                try JSONSerialization.data(withJSONObject: value, options: .sortedKeys)
                    .write(to: file, options: .withoutOverwriting)
            }
            if state == "completed" {
                try write(["report": "Демо · \(project). Проверки пройдены, замечаний нет."],
                          to: worker.appending(path: "result.json"))
            }
            try write(["state": state, "kind": kind, "name": name, "updated": time + 72,
                       "model": kind == "agy" ? "gemini-4-neon" : "gpt-6.2-sol", "effort": "high",
                       "tokens": ["input": 1200 + i * 12, "output": 345 + i]],
                      to: worker.appending(path: "status.json"))
            try write(["route": "work-\(route)", "name": title, "project": "/Demo/\(project)",
                       "host": i % 3 == 1 ? "agy" : "codex", "phase": phase, "count": 1, "created": time],
                      to: run.appending(path: "run.json"))
        }
        try Data(catalog.utf8).write(to: config, options: .withoutOverwriting)
    }

    // A user may have changed another section of the original demo. Only
    // recognize stock coordinates. Custom layouts always win.
    static func legacyLayout(_ entry: Doc) -> Bool {
        let positions: [String: [Int]]
        switch entry["key"].str {
        case "a000000000000001":
            positions = ["contract": [12,95], "implementation": [186,12], "tests": [186,178],
                         "integrate": [360,95], "race": [360,193]]
        case "a000000000000002":
            positions = ["audit": [12,48], "report": [214,48]]
        default: return false
        }
        return entry["layout"] == .object(positions.mapValues { .array($0.map(Doc.number)) })
    }

    private static let catalog = """
    {
      "version": 2, "name": "Agent Routes Demo", "timeout_minutes": 30, "tray": true,
      "targets": {
        "codex": {"name": "Codex", "kind": "codex"},
        "hermes": {"name": "Hermes", "kind": "hermes", "profile": "demo"},
        "neon": {"name": "Neon", "kind": "agy"}
      },
      "routes": {
        "work-hermes": {"name": "Hermes", "limit": 2, "participants": [
          {"id": "1000000000000001", "integration": "hermes", "specialization": "Разработка"}
        ]},
        "work-mixed": {"name": "Mixed", "limit": 3, "participants": [
          {"id": "2000000000000001", "integration": "hermes", "specialization": "Разработка"},
          {"id": "2000000000000002", "integration": "codex", "specialization": "Проверка кода"}
        ]},
        "work-neon": {"name": "Neon", "limit": 2, "participants": [
          {"id": "3000000000000001", "integration": "neon", "specialization": "Анализ интерфейса"}
        ]}
      },
      "workflows": {
        "android": {
          "key": "a000000000000001", "name": "Android", "installed": true,
          "graph": {
            "kind": "workflow", "limit": 2,
            "description": "Исследовать поиск и составить план. Параллельно подготовить реализацию и тесты, провести ревью и проверить быстрый ввод.",
            "nodes": [
              {"id": "research", "phase": "investigate", "routes": ["work-neon"],
               "outcome": "Исследовать текущий экран поиска.",
               "acceptance": "Известны источники данных и причины потери результатов."},
              {"id": "plan", "phase": "investigate", "lead": true, "requires": ["research"],
               "outcome": "Составить план реализации экрана поиска.",
               "acceptance": "Учтены загрузка, пустая выдача и ошибка сети."},
              {"id": "implementation", "phase": "implement", "requires": ["plan"],
               "routes": ["work-hermes"], "writes": ["app/src/main"],
               "outcome": "Реализовать экран поиска поездок.",
               "acceptance": "Каждое состояние доступно в предпросмотре."},
              {"id": "tests", "phase": "implement", "requires": ["plan"],
               "participants": [{"id": "4000000000000001", "integration": "codex",
                                  "name": "Тестировщик", "specialization": "Тесты интерфейса"}],
               "writes": ["app/src/test"], "outcome": "Покрыть переходы между состояниями.",
               "acceptance": "Тесты воспроизводимы без доступа к сети."},
              {"id": "review", "phase": "review", "requires": ["implementation", "tests"],
               "reviews": "implementation", "routes": ["work-mixed"],
               "outcome": "Проверить сборку приложения с новыми тестами.",
               "acceptance": "Приложение собирается, все тесты проходят."},
              {"id": "rapid-input", "phase": "investigate", "requires": ["review"], "routes": ["work-neon"],
               "outcome": "Проверить быстрый ввод нескольких запросов.",
               "acceptance": "Экран показывает результаты только последнего запроса."}
            ]
          }
        },
        "review": {
          "key": "a000000000000002", "name": "Проверка доступности", "installed": true,
          "graph": {"kind": "workflow", "description": "Проверить подписи элементов и порядок фокуса.",
            "nodes": [
              {"id": "audit", "phase": "review", "routes": ["work-neon"],
               "outcome": "Пройти экран с TalkBack.", "acceptance": "Все действия имеют понятные названия."},
              {"id": "report", "phase": "investigate", "lead": true, "requires": ["audit"],
               "outcome": "Составить список замечаний.", "acceptance": "Для каждого указаны шаги воспроизведения."}
            ]}
        },
        "release": {
          "key": "a000000000000003", "name": "Подготовка к выпуску", "installed": true,
          "graph": {"kind": "multi", "workflows": ["android", "review"],
                    "description": "Разработка Android-экрана и проверка его доступности перед выпуском."}
        }
      }
    }
    """
}
#endif
#if DEBUG
extension DemoFixtures {
    // All activity is simulated in memory. Persisted demo catalogs and history
    // are untouched when the playback loops, pauses or the window closes.
    static func liveRows(frame: Int, russian: Bool) -> [Doc] {
        func t(_ en: String, _ ru: String) -> String { russian ? ru : en }
        let phases = [
            ["running", "completed", "queued"], ["running", "completed", "running"],
            ["completed", "completed", "failed"], ["completed", "completed", "running"],
            ["completed", "completed", "completed"]
        ]
        let agents = [("Hermes", "gpt-6.2-sol", "hermes"), ("Codex", "gpt-6.2-sol", "codex"), ("Neon", "gemini-4-neon", "agy")]
        let steps = [
            ("android", "implementation", "implement", "build", 1, t("Implement trip search.", "Собрать экран поиска поездок.")),
            ("review", "audit", "review", "audit", 1, t("Check keyboard access before continuing.", "Проверить навигацию с клавиатуры перед продолжением работы.")),
            ("android", "review", "review", "build", 1, t("Continue with the focus fixes from the audit.", "Продолжить с учётом замечаний по фокусу.")),
            ("review", "audit", "review", "final", 2, t("Repeat the audit after integration.", "Повторить проверку после объединения изменений."))
        ]
        return steps.indices.reversed().map { index in
            let (workflow, step, phase, call, pass, reason) = steps[index]
            let states = index == 3 ? phases[frame % phases.count] : ["completed"]
            let jobs: [Doc] = states.enumerated().map { i, state in
                let (name, model, provider) = agents[i]
                let detail: String
                switch state {
                case "running": detail = t("Checking focus order and keyboard shortcuts.", "Проверяет порядок фокуса и сочетания клавиш.")
                case "failed": detail = t("Request timed out. A retry is pending.", "Истекло время ожидания. Готовится повторный запуск.")
                case "queued": detail = t("Waiting for a free slot.", "Задание начнётся, когда освободится место.")
                default: detail = t("All controls are reachable from the keyboard.", "Все элементы доступны с клавиатуры.")
                }
                return .object(["worker": .number(i + 1), "state": .string(state), "name": .string(name),
                                "detail": .string(detail), "recipient": .object(["model": .string(model),
                                "effort": .string("high"), "provider": .string(provider)])])
            }
            let state = states.contains("running") ? "running" : states.contains("failed") ? "failed" : "completed"
            return .object([
                "simulation": .bool(true), "invocation_id": .string("demo-task"), "run_id": .string("demo-\(index)"),
                "command_id": .string("release"), "title": .string(t("Trip search", "Поиск поездок")),
                "invocation_index": .number(index+1), "workflow": .string(workflow), "step": .string(step),
                "workflow_call_id": .string(call), "workflow_pass": .number(pass), "workflow_reason": .string(reason),
                "workspace": .string("/Demo/TrailNotes"), "host": .string("Codex"), "phase": .string(phase),
                "state": .string(state), "workers": .array(jobs)
            ])
        }
    }
}
#endif
