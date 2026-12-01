import AppIntents
import Foundation

// "Ask Tony": opens Inbox straight into voice mode. Shows up in the Action Button's
// Shortcut list, the Shortcuts app and Siri ("Ask Inbox") like other apps' voice actions.
let assistantRequested = Notification.Name("InboxAssistantRequested")
let assistantRequestKey = "assistantRequestedAt"

struct AskAssistantIntent: AppIntent {
    static var title: LocalizedStringResource = "Ask Tony"
    static var description = IntentDescription("Talk to Tony, your assistant: messages, Revolut requests, calendar, training and more.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        // Remembered for a cold start (the web app picks it up once it has loaded) …
        UserDefaults(suiteName: inboxAppGroup)?.set(Date().timeIntervalSince1970, forKey: assistantRequestKey)
        // … and announced straight away when Inbox is already running.
        NotificationCenter.default.post(name: assistantRequested, object: nil)
        return .result()
    }
}

struct InboxAppShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: AskAssistantIntent(),
                    phrases: ["Ask Tony in \(.applicationName)", "Talk to Tony in \(.applicationName)", "\(.applicationName) Tony"],
                    shortTitle: "Tony",
                    systemImageName: "waveform")
    }
}
