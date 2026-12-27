import SwiftUI
import SlexUi

enum IntegrationKind: String, CaseIterable {
    case codex, hermes, agy, opencode, zai
    var title: String {
        switch self {
        case .codex: "Codex"
        case .hermes: "Hermes"
        case .agy: "Antigravity"
        case .opencode: "OpenCode"
        case .zai: "Z.ai"
        }
    }
    var symbol: String {
        switch self {
        case .codex: "chevron.left.forwardslash.chevron.right"
        case .hermes: "paperplane"
        case .agy: "sparkles"
        case .opencode: "terminal"
        case .zai: "bolt"
        }
    }
    var tint: Color {
        switch self {
        case .codex: SlexInk.teal
        case .hermes: SlexInk.review
        case .agy: SlexInk.caution
        case .opencode, .zai: SlexInk.accent
        }
    }
    var usesProxy: Bool { self == .hermes || self == .opencode || self == .zai }

    func switching(from connection: Doc) -> Doc {
        var next = connection
        next["kind"] = .string(rawValue)
        if self != .hermes {
            next["profile"] = .string("")
            next["codex_login"] = .bool(false)
        }
        if self != .agy {
            next["google_login"] = .bool(false)
            next["keyring_account"] = .null
        }
        if !usesProxy { next["proxy"] = .string("default") }
        return next
    }
}

extension Panel {
    func integrationModels(for connection: Doc, key: String? = nil, refresh: Bool = false) async throws -> Doc {
        #if DEBUG && AGENT_ROUTES_DEMO
        let kind = connection["kind"].str
        let codex = kind == "codex" || connection["codex_login"].yes
        let names = switch kind {
        case "agy": ["gemini-4-neon", "gemini-pro"]
        case "zai": ["zai-coding-plan/glm"]
        case "opencode": ["demo/open", "demo/fast"]
        default: ["gpt-6.2-sol", "gpt-5"]
        }
        let levels = kind == "zai" ? ["default"]
            : ["low", "medium", "high", "xhigh"] + (codex ? [] : ["max", "default"])
        return .object(["available": .bool(true), "models": .array(names.map(Doc.string)),
                        "levels": .array(levels.map(Doc.string))])
        #else
        var args: [String: Doc] = key.map { ["key": .string($0)] } ?? ["connection": connection]
        if refresh { args["refresh"] = .bool(true) }
        let reader = connection["kind"].str == "agy" ? modelReader : engine
        return try await reader.send("models", args)
        #endif
    }
}

struct ModelField: View {
    @Environment(Panel.self) private var p
    @Binding var model: String
    // Assignment fields allow the lead to choose. A connection check needs a concrete model.
    var choices: [String]? = nil

    var body: some View {
        let lead = p.t("Lead decides", "Решает ведущий")
        let reset = choices == nil ? p.t("Clear model", "Очистить модель")
                                   : p.t("Let the lead choose the model", "Вернуть выбор модели ведущему")
        let label = p.t("Model", "Модель")
        LabeledContent(label) {
            HStack(spacing: 5) {
                TextField(label, text: $model, prompt: Text(choices == nil ? p.t("Enter ID", "Введите ID") : lead))
                    .labelsHidden().textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("model.input")
                if !model.isEmpty {
                    Button(reset, systemImage: "xmark.circle.fill") { model = "" }
                        .labelStyle(.iconOnly).buttonStyle(.borderless)
                        .help(reset).accessibilityIdentifier("model.clear")
                }
                if let choices, !choices.isEmpty {
                    let title = p.t("Available models", "Доступные модели")
                    Menu {
                        Picker(title, selection: $model) {
                            Text(lead).tag("")
                            if !model.isEmpty && !choices.contains(model) { Text(model).tag(model) }
                            ForEach(choices, id: \.self) { Text($0).tag($0) }
                        }.pickerStyle(.inline)
                    } label: { Label(title, systemImage: "chevron.up.chevron.down") }
                    .menuStyle(.button).menuIndicator(.hidden)
                    .buttonStyle(SlexActionStyle(.icon)).help(title).accessibilityLabel(title)
                }
            }
        }
    }
}

/// Only include settings that affect discovery. Antigravity needs the opaque
/// account pin to verify a bound Google login before starting ACP.
struct ModelDiscovery: Equatable {
    let settings: Doc
    let refresh: Int

    init?(connection: Doc, visible: Bool, refresh: Int) {
        let profile = connection["profile"].str
        guard visible, IntegrationKind(rawValue: connection["kind"].str) != nil,
              profile.isEmpty || Doc.validStepID(profile) else { return nil }
        settings = .object([
            "kind": connection["kind"], "profile": .string(profile),
            "codex_login": .bool(connection["codex_login"].yes),
            "google_login": .bool(connection["google_login"].yes),
            "keyring_account": connection["kind"].str == "agy" ? connection["keyring_account"] : .null
        ])
        self.refresh = refresh
    }
}

struct IntegrationFields: View {
    @Environment(Panel.self) private var p
    @Binding var connection: Doc
    @ObservedObject var editor: EditorSession
    @State private var models = Doc.null
    @State private var refresh = 0
    @State private var handledRefresh = 0
    @State private var loading = false
    @State private var loadError = ""
    @State private var model = ""
    @State private var effort = ""
    @State private var working = false
    @State private var outcome = ""
    @State private var success = false

    private var kind: IntegrationKind { IntegrationKind(rawValue: connection["kind"].str) ?? .codex }
    private var available: [String] { models.levels(for: model) }
    private var selectedEffort: String { available.contains(effort) ? effort : available.first ?? "" }
    private var discovery: ModelDiscovery? {
        ModelDiscovery(connection: connection, visible: p.tab == 3 && p.revision != .null, refresh: refresh)
    }

    var body: some View {
        Section(p.t("Connection", "Подключение")) {
            Picker(p.t("Client", "Клиент"), selection: Binding(
                get: { kind }, set: { connection = $0.switching(from: connection) }
            )) {
                ForEach(IntegrationKind.allCases, id: \.self) { client in
                    Label(client.title, systemImage: client.symbol).tag(client)
                }
            }
            if kind == .hermes {
                TextField(p.t("Profile", "Профиль"), text: $connection["profile"].text)
                if !connection["profile"].str.isEmpty && !Doc.validStepID(connection["profile"].str) {
                    InvalidIdentifier()
                }
                Toggle(p.t("Use Codex login", "Вход через Codex"), isOn: $connection["codex_login"].toggle)
            }
            if kind == .agy { google }
            if kind.usesProxy {
                TextField(p.t("Proxy", "Прокси"), text: $connection["proxy"].text)
                Text(p.t("Use default, direct, @name or a local HTTP proxy.",
                         "Укажите default, direct, @имя или локальный HTTP-прокси."))
                    .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            }
        }
        .disabled(working)
        .onChange(of: [connection["kind"], connection["profile"], connection["codex_login"], connection["google_login"], connection["keyring_account"]]) {
            models = .null
            model = ""
            effort = ""
            loadError = ""
        }
        .task(id: discovery) { [discovery] in
            guard let discovery else { loading = false; return }
            await loadModels(discovery)
        }
        diagnostics
    }

    private func loadModels(_ request: ModelDiscovery) async {
        guard !Task.isCancelled, request == discovery else { return }
        loading = true
        loadError = ""
        do {
            let force = request.refresh != handledRefresh
            handledRefresh = request.refresh
            // Debounce automatic loads only. Consume a click on its own connection.
            if !force { try await Task.sleep(for: .milliseconds(150)) }
            let list = try await p.integrationModels(for: request.settings, refresh: force)
            guard !Task.isCancelled, request == discovery else { return }
            loadError = p.message(list["warning"].str)
            if kind == .agy && list["models"].list.isEmpty && !names.isEmpty {
                models["available"] = list["available"]
            } else if loadError.isEmpty || names.isEmpty || !list["models"].list.isEmpty {
                if names.isEmpty && model.isEmpty { model = list["models"][0].str }
                models = list
            }
        } catch {
            guard !Task.isCancelled, request == discovery else { return }
            loadError = p.message(error.localizedDescription)
        }
        loading = false
    }

    @ViewBuilder private var google: some View {
        Picker(p.t("Authentication", "Авторизация"), selection: $connection["google_login"].toggle) {
            Text("Gemini API").tag(false)
            Text("Google").tag(true)
        }
        if connection["google_login"].yes {
            if connection["keyring_account"].str.isEmpty {
                Button(p.t("Bind current account", "Привязать текущий аккаунт"), systemImage: "person.crop.circle.badge.checkmark") {
                    Task { await inspect(.bind) }
                }.buttonStyle(SlexActionStyle())
            } else {
                HStack {
                    Label(p.t("Account bound", "Аккаунт привязан"), systemImage: "person.crop.circle.badge.checkmark")
                    Spacer()
                    Button(p.t("Unbind", "Отвязать"), systemImage: "person.crop.circle.badge.minus") {
                        connection["keyring_account"] = .null
                    }.buttonStyle(SlexActionStyle())
                }
            }
        } else {
            Text(p.t("Uses GEMINI_API_KEY from the app environment.",
                     "Используется GEMINI_API_KEY из окружения приложения."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }
    }

    private var names: [String] { models["models"].list.map(\.str) }

    private var diagnostics: some View {
        Section(p.t("Models", "Модели")) {
            HStack {
                if models != .null {
                    let found = models["available"].yes
                    Label(found ? p.t("Client found", "Клиент найден") : p.t("Client not found", "Клиент не найден"),
                          systemImage: found ? "checkmark.circle" : "exclamationmark.triangle")
                        .foregroundStyle(found ? SlexInk.positive : SlexInk.caution)
                    CountText(names.count).foregroundStyle(SlexInk.secondary)
                } else if loading {
                    Text(p.t("Loading models…", "Загружаем модели…")).foregroundStyle(SlexInk.secondary)
                }
                Spacer()
                if loading { ProgressView().controlSize(.small) }
                let title = p.t("Refresh models", "Обновить модели")
                Button(title, systemImage: "arrow.clockwise") { refresh += 1 }
                    .buttonStyle(SlexActionStyle(.icon)).help(title).accessibilityLabel(title)
                    .accessibilityIdentifier("integration.refreshModels")
                    .disabled(loading || discovery == nil)
            }
            if !loadError.isEmpty {
                Label(loadError, systemImage: "exclamationmark.triangle").foregroundStyle(SlexInk.caution)
            }
            if models != .null {
                if names.isEmpty {
                    Text(p.t("No local model list. Enter a model ID to check your configuration.",
                             "У клиента нет локального списка моделей. Введите ID модели для проверки."))
                        .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                } else {
                    modelList
                }
                ModelField(model: $model)
            }
            if !available.isEmpty {
                Picker(p.t("Effort", "Усилие"), selection: Binding(get: { selectedEffort }, set: { effort = $0 })) {
                    ForEach(available, id: \.self) { Text($0) }
                }
            } else if models != .null {
                Text(p.t("No supported effort levels for this model.", "У модели нет совместимых уровней усилия."))
                    .foregroundStyle(SlexInk.caution)
            }
            #if DEBUG && AGENT_ROUTES_DEMO
            Text(p.t("Demo simulates account binding and checks without contacting providers.",
                     "Демо имитирует привязку и проверку без обращения к провайдерам."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            #else
            Text(p.t("Checks local configuration without sending a model request. The test model and effort are not saved.",
                     "Проверяются локальные настройки без запроса к модели. Модель и усилие для проверки не сохраняются."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            #endif
            if models != .null {
                Button(p.t("Check configuration", "Проверить настройки"), systemImage: "checkmark.shield") {
                    Task { await inspect(.check) }
                }.buttonStyle(SlexActionStyle())
                    .disabled(model.isEmpty || selectedEffort.isEmpty || discovery == nil || loading)
            }
            if working { ProgressView().controlSize(.small) }
            if !outcome.isEmpty {
                Label(outcome, systemImage: success ? "checkmark.circle" : "exclamationmark.triangle")
                    .foregroundStyle(success ? SlexInk.positive : SlexInk.caution)
            }
        }
        .disabled(working)
        .onChange(of: [connection, .string(model), .string(selectedEffort)]) { outcome = "" }
    }

    private var modelList: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 160), spacing: 8)], alignment: .leading, spacing: 8) {
            ForEach(names, id: \.self) { name in
                let selected = name == model
                Button(name, systemImage: selected ? "checkmark.circle.fill" : "circle") {
                    model = name
                }
                .buttonStyle(SlexActionStyle()).controlSize(.small)
                .lineLimit(1).truncationMode(.middle).help(name)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }.padding(.vertical, 4)
    }

    private enum Inspection { case bind, check }

    // Account lookup and connection checks still require an explicit action.
    private func inspect(_ action: Inspection) async {
        guard !working, !editor.busy else { return }
        if action == .bind {
            guard kind == .agy, connection["google_login"].yes, connection["keyring_account"].str.isEmpty else { return }
        }
        let draft = connection
        let original = editor.original
        working = true
        outcome = ""
        defer { working = false }
        do {
            let result: Doc
            #if DEBUG && AGENT_ROUTES_DEMO
            try await Task.sleep(for: .milliseconds(300))
            result = .object(["keyring_account": .string("demo-account")])
            #else
            if action == .bind {
                result = try await p.engine.send("current_google_account", [:])
            } else {
                result = try await p.engine.send("test_connection", [
                    "connection": draft, "model": .string(model), "effort": .string(selectedEffort)
                ])
            }
            #endif
            guard original == editor.original, connection == draft, !editor.busy else { return }
            if action == .bind {
                guard !result["keyring_account"].str.isEmpty else { throw Problem("cannot verify agy account") }
                connection["keyring_account"] = result["keyring_account"]
            } else {
                outcome = p.t("Configuration verified", "Настройки проверены")
                success = true
            }
        } catch {
            guard original == editor.original, connection == draft else { return }
            success = false
            outcome = p.message(error.localizedDescription)
        }
    }
}
