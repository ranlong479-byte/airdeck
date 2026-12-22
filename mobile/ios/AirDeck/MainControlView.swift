import SwiftUI

struct MainControlView: View {
    @Bindable var client: AirDeckClient
    @State private var speech = SpeechDraftRecorder()

    enum DeckTab: String, CaseIterable {
        case ai = "AI 语音草稿"
        case trackpad = "虚拟触摸板"
        case keyboard = "键盘快捷键"
    }

    @State private var activeTab: DeckTab = .ai
    @State private var draftText = ""
    @State private var draftPrefix = ""
    @State private var speechLocale = "zh-CN"
    @State private var typeText = ""
    @State private var tapClickEnabled = true
    @State private var zoomScale: CGFloat = 1.0
    @State private var pointerX: Int = 640
    @State private var pointerY: Int = 400
    @State private var showPairing = false

    var body: some View {
        ZStack(alignment: .bottom) {
            Color(red: 0.043, green: 0.055, blue: 0.078).ignoresSafeArea()

            VStack(spacing: 0) {
                topBar
                screenCanvas
                tabBar
                deckPanel
            }

            if let toast = client.toastMessage ?? speech.errorMessage {
                Text(toast)
                    .font(.caption.weight(.medium))
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(.ultraThinMaterial, in: Capsule())
                    .padding(.bottom, 12)
                    .transition(.opacity)
            }
        }
        .sheet(isPresented: $showPairing) {
            PairingView(client: client) { showPairing = false }
        }
    }

    // MARK: - Top Bar
    private var topBar: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(client.connected ? Color.green : Color.orange)
                .frame(width: 8, height: 8)
            Text(client.statusLabel)
                .font(.caption.bold())
                .lineLimit(1)
            Spacer()

            Menu {
                ForEach(InputMode.allCases) { m in
                    Button(m.title) { Task { await client.setMode(m) } }
                }
            } label: {
                Text(client.mode.title)
                    .font(.caption2.bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 5)
                    .background(Color.white.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
            }

            Menu {
                ForEach(AntigravityModel.allCases) { m in
                    Button(m.label) { client.selectedModel = m }
                }
            } label: {
                Text(client.selectedModel.label)
                    .font(.caption2.bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 5)
                    .background(Color.cyan.opacity(0.2), in: RoundedRectangle(cornerRadius: 8))
            }

            Button {
                Task { await client.emergencyStop() }
            } label: {
                Text("停止")
                    .font(.caption.bold())
                    .foregroundStyle(.white)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(Color.red.opacity(0.85), in: RoundedRectangle(cornerRadius: 8))
            }

            Button { showPairing = true } label: {
                Image(systemName: "gearshape.fill")
                    .font(.caption)
                    .padding(6)
                    .background(Color.white.opacity(0.1), in: Circle())
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(Color.white.opacity(0.05))
    }

    // MARK: - Live Mac Screen
    private var screenCanvas: some View {
        GeometryReader { geo in
            ZStack(alignment: .topTrailing) {
                Color.black

                if let image = client.screenImage {
                    let imgAspect = image.size.width / max(image.size.height, 1)
                    let boxAspect = geo.size.width / max(geo.size.height, 1)
                    let renderedSize: CGSize = imgAspect > boxAspect
                        ? CGSize(width: geo.size.width, height: geo.size.width / imgAspect)
                        : CGSize(width: geo.size.height * imgAspect, height: geo.size.height)

                    ScrollView([.horizontal, .vertical], showsIndicators: false) {
                        Image(uiImage: image)
                            .resizable()
                            .aspectRatio(contentMode: .fit)
                            .frame(width: renderedSize.width * zoomScale, height: renderedSize.height * zoomScale)
                            .contentShape(Rectangle())
                            .onTapGesture { loc in
                                guard tapClickEnabled else { return }
                                let w = max(renderedSize.width * zoomScale, 1)
                                let h = max(renderedSize.height * zoomScale, 1)
                                let x = Int((loc.x / w) * CGFloat(client.frameWidth))
                                let y = Int((loc.y / h) * CGFloat(client.frameHeight))
                                pointerX = max(0, min(client.frameWidth - 1, x))
                                pointerY = max(0, min(client.frameHeight - 1, y))
                                Task { await client.sendAct(["click \(pointerX) \(pointerY)"], toast: "点击 (\(pointerX), \(pointerY))") }
                            }
                            .gesture(
                                MagnificationGesture().onChanged { val in
                                    zoomScale = max(1.0, min(3.0, val))
                                }
                            )
                            .frame(minWidth: geo.size.width, minHeight: geo.size.height)
                    }
                } else {
                    VStack(spacing: 8) {
                        ProgressView()
                        Text("等待 Mac 画面帧…\n请确认 Mac 已启动 AirDeck.app")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }

                HStack(spacing: 6) {
                    Button(tapClickEnabled ? "点屏: 开" : "点屏: 关") { tapClickEnabled.toggle() }
                        .font(.caption2.bold())
                        .padding(.horizontal, 8).padding(.vertical, 5)
                        .background(tapClickEnabled ? Color.cyan.opacity(0.35) : Color.black.opacity(0.6), in: Capsule())

                    Button(zoomScale > 1.05 ? "还原" : "放大") {
                        withAnimation(.easeInOut(duration: 0.2)) { zoomScale = zoomScale > 1.05 ? 1.0 : 1.8 }
                    }
                    .font(.caption2.bold())
                    .padding(.horizontal, 8).padding(.vertical, 5)
                    .background(Color.black.opacity(0.6), in: Capsule())

                    Button {
                        Task { await client.refreshObserve() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .font(.caption2.bold())
                            .padding(6)
                            .background(Color.black.opacity(0.6), in: Circle())
                    }
                }
                .padding(8)
            }
        }
    }

    // MARK: - Bottom Tabs
    private var tabBar: some View {
        HStack(spacing: 6) {
            ForEach(DeckTab.allCases, id: \.self) { tab in
                Button {
                    activeTab = tab
                } label: {
                    Text(tab.rawValue)
                        .font(.caption.bold())
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                        .background(
                            activeTab == tab ? Color.cyan.opacity(0.28) : Color.white.opacity(0.06),
                            in: RoundedRectangle(cornerRadius: 10)
                        )
                }
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(Color.white.opacity(0.04))
    }

    // MARK: - Control Deck Panels
    @ViewBuilder
    private var deckPanel: some View {
        switch activeTab {
        case .ai:
            aiDraftPanel
        case .trackpad:
            trackpadPanel
        case .keyboard:
            keyboardPanel
        }
    }

    private var aiDraftPanel: some View {
        VStack(spacing: 8) {
            if !client.tasks.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(client.tasks.suffix(3).reversed()) { t in
                            VStack(alignment: .leading, spacing: 2) {
                                Text("#\(t.id) · \(t.title)")
                                    .font(.caption2.bold())
                                    .foregroundStyle(.cyan)
                                if !t.latestNote.isEmpty {
                                    Text(t.latestNote)
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(2)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(8)
                            .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                }
                .frame(maxHeight: 92)
            }

            TextField("按住说话生成可编辑草稿，或直接输入发给 Antigravity…", text: $draftText, axis: .vertical)
                .lineLimit(2...4)
                .padding(10)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))

            HStack(spacing: 8) {
                Button(speechLocale == "zh-CN" ? "中文" : "EN") {
                    speechLocale = speechLocale == "zh-CN" ? "en-US" : "zh-CN"
                }
                .font(.caption.bold())
                .padding(.horizontal, 10).padding(.vertical, 11)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))

                // Sharkode-style Hold-to-Speak -> Editable Draft
                Text(speech.isRecording ? "松手确认草稿…" : "按住说话（生成草稿）")
                    .font(.subheadline.bold())
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 11)
                    .background(
                        speech.isRecording ? Color.red.opacity(0.65) : Color.cyan.opacity(0.25),
                        in: RoundedRectangle(cornerRadius: 12)
                    )
                    .gesture(
                        DragGesture(minimumDistance: 0)
                            .onChanged { _ in
                                if !speech.isRecording {
                                    draftPrefix = draftText.isEmpty ? "" : draftText + " "
                                    speech.start(localeIdentifier: speechLocale) { partial in
                                        draftText = (draftPrefix + partial).trimmingCharacters(in: .whitespaces)
                                    }
                                }
                            }
                            .onEnded { _ in speech.stop() }
                    )

                Button("发送") {
                    let msg = draftText
                    draftText = ""
                    Task { await client.sendTask(msg) }
                }
                .font(.subheadline.bold())
                .foregroundStyle(.white)
                .padding(.horizontal, 16).padding(.vertical, 11)
                .background(LinearGradient(colors: [.cyan, .indigo], startPoint: .leading, endPoint: .trailing), in: RoundedRectangle(cornerRadius: 12))
            }
        }
        .padding(12)
    }

    private var trackpadPanel: some View {
        VStack(spacing: 8) {
            RoundedRectangle(cornerRadius: 14)
                .fill(Color.white.opacity(0.06))
                .overlay(
                    RoundedRectangle(cornerRadius: 14)
                        .stroke(Color.cyan.opacity(0.35), style: StrokeStyle(lineWidth: 1, dash: [6]))
                )
                .overlay(
                    Text("单指拖动移动指针 · 轻点左键点击\n坐标 (\(pointerX), \(pointerY))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                )
                .frame(height: 145)
                .gesture(
                    DragGesture(minimumDistance: 4)
                        .onChanged { val in
                            pointerX = max(0, min(client.frameWidth - 1, pointerX + Int(val.translation.width * 0.35)))
                            pointerY = max(0, min(client.frameHeight - 1, pointerY + Int(val.translation.height * 0.35)))
                        }
                        .onEnded { _ in
                            Task { await client.sendAct(["move \(pointerX) \(pointerY)"]) }
                        }
                )
                .onTapGesture {
                    Task { await client.sendAct(["click \(pointerX) \(pointerY)"], toast: "点击 (\(pointerX), \(pointerY))") }
                }

            HStack(spacing: 6) {
                quickKey("上滚", "scroll up 4")
                quickKey("下滚", "scroll down 4")
                quickKey("回车", "press return")
                quickKey("Esc", "press escape")
            }
        }
        .padding(12)
    }

    private var keyboardPanel: some View {
        VStack(spacing: 8) {
            HStack(spacing: 8) {
                TextField("直接键入 Mac 当前焦点输入框…", text: $typeText)
                    .padding(10)
                    .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                Button("键入") {
                    guard !typeText.isEmpty else { return }
                    let escaped = typeText
                        .replacingOccurrences(of: "\\", with: "\\\\")
                        .replacingOccurrences(of: "\"", with: "\\\"")
                    typeText = ""
                    Task { await client.sendAct(["type \"\(escaped)\""], toast: "已输入文字") }
                }
                .font(.subheadline.bold())
                .foregroundStyle(.white)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.cyan, in: RoundedRectangle(cornerRadius: 10))
            }

            let keys: [(String, String)] = [
                ("Return", "press return"), ("Tab", "press tab"), ("⌫", "press backspace"), ("Esc", "press escape"), ("Space", "press space"),
                ("⌘C", "press cmd+c"), ("⌘V", "press cmd+v"), ("⌘Z", "press cmd+z"), ("⌘T", "press cmd+t"), ("⌘W", "press cmd+w"),
                ("↑", "press up"), ("↓", "press down"), ("←", "press left"), ("→", "press right"), ("⌘A", "press cmd+a"),
            ]
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 5), spacing: 6) {
                ForEach(keys, id: \.0) { label, cmd in
                    quickKey(label, cmd)
                }
            }
        }
        .padding(12)
    }

    private func quickKey(_ title: String, _ command: String) -> some View {
        Button {
            Task { await client.sendAct([command], toast: title) }
        } label: {
            Text(title)
                .font(.caption.bold())
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 9))
        }
    }
}
