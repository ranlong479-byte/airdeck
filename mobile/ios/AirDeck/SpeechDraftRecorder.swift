import AVFoundation
import Foundation
import Observation
import Speech

/// Native iOS speech-to-editable-draft recorder (Sharkode-style: hold to speak -> edit draft -> send).
@MainActor
@Observable
final class SpeechDraftRecorder {
    var isRecording = false
    var errorMessage: String?

    private let audioEngine = AVAudioEngine()
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?

    func start(localeIdentifier: String = "zh-CN", onPartial: @escaping @MainActor (String) -> Void) {
        stop()
        errorMessage = nil
        SFSpeechRecognizer.requestAuthorization { [weak self] authStatus in
            Task { @MainActor in
                guard let self else { return }
                guard authStatus == .authorized else {
                    self.errorMessage = "请在系统设置中允许 AirDeck 使用语音识别"
                    return
                }
                self.beginAudioSession(localeIdentifier: localeIdentifier, onPartial: onPartial)
            }
        }
    }

    private func beginAudioSession(localeIdentifier: String, onPartial: @escaping @MainActor (String) -> Void) {
        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier)),
              recognizer.isAvailable
        else {
            errorMessage = "语音识别服务暂不可用"
            return
        }

        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            self.recognitionRequest = request

            let inputNode = audioEngine.inputNode
            let format = inputNode.outputFormat(forBus: 0)
            inputNode.removeTap(onBus: 0)
            inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
                request.append(buffer)
            }

            audioEngine.prepare()
            try audioEngine.start()
            isRecording = true

            recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
                Task { @MainActor in
                    guard let self else { return }
                    if let result {
                        onPartial(result.bestTranscription.formattedString)
                    }
                    if error != nil || (result?.isFinal == true) {
                        self.stop()
                    }
                }
            }
        } catch {
            errorMessage = "麦克风启动失败：\(error.localizedDescription)"
            stop()
        }
    }

    func stop() {
        if audioEngine.isRunning {
            audioEngine.stop()
            audioEngine.inputNode.removeTap(onBus: 0)
        }
        recognitionRequest?.endAudio()
        recognitionRequest = nil
        recognitionTask?.cancel()
        recognitionTask = nil
        isRecording = false
    }
}
