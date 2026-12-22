import SwiftUI

struct PairingView: View {
    @Bindable var client: AirDeckClient
    var onDismiss: (() -> Void)? = nil

    @State private var pairURLInput = ""
    @State private var manualHost = "https://airdeck-mac.tailnet.ts.net"
    @State private var manualToken = ""
    @State private var showScanner = false
    @State private var errorText: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 18) {
                    VStack(spacing: 8) {
                        Image(systemName: "paperplane.circle.fill")
                            .font(.system(size: 54))
                            .foregroundStyle(LinearGradient(colors: [.cyan, .indigo], startPoint: .topLeading, endPoint: .bottomTrailing))
                        Text("连接你的 Mac · AirDeck")
                            .font(.title2.bold())
                        Text("手机端开启官方 Tailscale App 后，扫描 Mac 控制台二维码即可在任何网络下安全连接。")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding(.top, 12)

                    Button {
                        showScanner = true
                    } label: {
                        Label("扫描 Mac 配对二维码", systemImage: "qrcode.viewfinder")
                            .font(.headline)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.cyan)

                    VStack(alignment: .leading, spacing: 8) {
                        Text("或直接粘贴配对链接 (/pair?token=...)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        TextField("https://airdeck-mac....ts.net/pair?token=...", text: $pairURLInput)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .padding(12)
                            .background(Color.white.opacity(0.07), in: RoundedRectangle(cornerRadius: 12))
                        Button("通过链接配对") {
                            if let cfg = AirDeckConfig.parsePairURL(pairURLInput) {
                                client.pair(with: cfg)
                                onDismiss?()
                            } else {
                                errorText = "链接格式不正确，请粘贴完整的 /pair?token=... 链接"
                            }
                        }
                        .buttonStyle(.bordered)
                        .frame(maxWidth: .infinity)
                    }
                    .padding(14)
                    .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 16))

                    DisclosureGroup("手动输入地址与 Token") {
                        VStack(spacing: 10) {
                            TextField("Mac 地址 (Tailscale HTTPS 或 LAN)", text: $manualHost)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .padding(10)
                                .background(Color.white.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))
                            SecureField("Pairing Token", text: $manualToken)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .padding(10)
                                .background(Color.white.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))
                            Button("保存并连接") {
                                let host = manualHost.trimmingCharacters(in: .whitespacesAndNewlines)
                                let tok = manualToken.trimmingCharacters(in: .whitespacesAndNewlines)
                                guard !host.isEmpty, !tok.isEmpty else {
                                    errorText = "请填写完整地址与 Token"
                                    return
                                }
                                client.pair(with: AirDeckConfig(baseURL: host, token: tok))
                                onDismiss?()
                            }
                            .buttonStyle(.borderedProminent)
                            .frame(maxWidth: .infinity)
                        }
                        .padding(.top, 8)
                    }
                    .padding(14)
                    .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 16))

                    if let errorText {
                        Text(errorText)
                            .font(.footnote)
                            .foregroundStyle(.red)
                    }

                    if client.config != nil {
                        Button(role: .destructive) {
                            client.unpair()
                        } label: {
                            Text("断开并清除当前配对")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                    }
                }
                .padding(20)
            }
            .background(Color(red: 0.043, green: 0.055, blue: 0.078))
            .navigationTitle("AirDeck 配对")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if let onDismiss {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("完成", action: onDismiss)
                    }
                }
            }
            .sheet(isPresented: $showScanner) {
                QRScannerView { code in
                    if let cfg = AirDeckConfig.parsePairURL(code) {
                        client.pair(with: cfg)
                        onDismiss?()
                    } else {
                        pairURLInput = code
                        errorText = "未识别为 AirDeck 配对链接，请重试"
                    }
                }
            }
            .onAppear {
                if let existing = client.config {
                    manualHost = existing.baseURL
                    manualToken = existing.token
                }
            }
        }
    }
}
