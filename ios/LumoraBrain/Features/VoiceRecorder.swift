import AVFoundation
import Foundation
import Speech

/// Press-and-hold voice capture. Transcribes on the device when the system supports it;
/// the audio is never uploaded by the app, only the final text is saved as a record.
@MainActor
final class VoiceRecorder: ObservableObject {
    enum Phase: Equatable { case idle, listening, saved, cancelled, failed(String) }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var transcript = ""
    @Published private(set) var levels: [CGFloat] = Array(repeating: 0.15, count: 18)

    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "zh-CN"))
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var startedAt = Date()

    func start() async {
        transcript = ""
        phase = .listening
        startedAt = Date()
        guard await authorize() else {
            phase = .failed("请在系统设置中允许麦克风和语音识别")
            return
        }
        guard phase == .listening else { return }   // released while the permission prompt was up
        guard let recognizer, recognizer.isAvailable else {
            phase = .failed("语音识别暂不可用")
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            if recognizer.supportsOnDeviceRecognition { request.requiresOnDeviceRecognition = true }
            request.addsPunctuation = true
            self.request = request

            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            input.removeTap(onBus: 0)
            input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
                request.append(buffer)
                let level = Self.level(of: buffer)
                Task { @MainActor in self?.push(level: level) }
            }
            engine.prepare()
            try engine.start()

            task = recognizer.recognitionTask(with: request) { [weak self] result, error in
                let text = result?.bestTranscription.formattedString
                Task { @MainActor in
                    guard let self else { return }
                    if let text, self.phase == .listening || self.phase == .saved { self.transcript = text }
                    if error != nil, self.phase == .listening, self.transcript.isEmpty {
                        // Silence or a recogniser hiccup: keep listening UI, nothing to save yet.
                    }
                }
            }
        } catch {
            stopAudio()
            phase = .failed("无法开始录音")
        }
    }

    /// Ends capture and returns the final text (empty if nothing was heard).
    func finish() async -> String {
        guard phase == .listening else { return "" }
        request?.endAudio()
        // Give the recogniser a moment to deliver the final result.
        try? await Task.sleep(for: .milliseconds(450))
        stopAudio()
        let text = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
        phase = text.isEmpty ? .cancelled : .saved
        return text
    }

    func cancel() {
        stopAudio()
        transcript = ""
        phase = .cancelled
    }

    func reset() {
        phase = .idle
        transcript = ""
        levels = Array(repeating: 0.15, count: levels.count)
    }

    #if DEBUG
    func preview(_ text: String, saved: Bool) {
        transcript = text
        phase = saved ? .saved : .listening
        levels = (0..<levels.count).map { CGFloat(0.25 + 0.7 * abs(sin(Double($0) * 0.9))) }
    }
    #endif

    private func stopAudio() {
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        task?.cancel()
        task = nil
        request = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func push(level: CGFloat) {
        levels.removeFirst()
        levels.append(max(0.12, min(1, level)))
    }

    nonisolated private static func level(of buffer: AVAudioPCMBuffer) -> CGFloat {
        guard let data = buffer.floatChannelData?[0] else { return 0 }
        let count = Int(buffer.frameLength)
        guard count > 0 else { return 0 }
        var sum: Float = 0
        for index in stride(from: 0, to: count, by: 4) { sum += data[index] * data[index] }
        let rms = (sum / Float(max(1, count / 4))).squareRoot()
        return CGFloat(min(1, rms * 12))
    }

    private func authorize() async -> Bool {
        let speech = await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0) }
        }
        guard speech == .authorized else { return false }
        return await AVAudioApplication.requestRecordPermission()
    }
}
