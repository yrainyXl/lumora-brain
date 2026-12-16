import SwiftUI

/// Long-press voice capture: a capsule drops from the top with a glowing screen edge.
/// The waveform sits in the top row so a two-line transcript never pushes it down.
struct VoiceOverlay: View {
    @ObservedObject var recorder: VoiceRecorder
    var cancelArmed: Bool
    @State private var pulse = false

    var body: some View {
        ZStack(alignment: .top) {
            aura
            capsule
                .padding(.horizontal, 10)
                .padding(.top, 6)
                .transition(.move(edge: .top).combined(with: .opacity))
        }
        .allowsHitTesting(false)
        .onAppear { withAnimation(.easeInOut(duration: 1.6).repeatForever(autoreverses: true)) { pulse = true } }
    }

    private var listening: Bool { recorder.phase == .listening }

    private var aura: some View {
        let colors: [Color] = cancelArmed
            ? [.red.opacity(0.7), .orange.opacity(0.5), .red.opacity(0.7)]
            : [Palette.accent, Color(UIColor(hex: 0x9A6CFF)), Palette.warn, Palette.accent]
        return RoundedRectangle(cornerRadius: 54, style: .continuous)
            .strokeBorder(AngularGradient(colors: colors, center: .center), lineWidth: pulse ? 10 : 6)
            .blur(radius: pulse ? 16 : 10)
            .opacity(listening ? 0.9 : 0.35)
            .ignoresSafeArea()
    }

    private var capsule: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                if recorder.phase == .saved {
                    Circle().fill(Palette.done)
                        .overlay(Image(systemName: "checkmark").font(.system(size: 13, weight: .bold)).foregroundStyle(.white))
                        .frame(width: 30, height: 30)
                    Text("已记下").font(.subheadline.weight(.semibold))
                    Spacer()
                    Text("已保存为一条记录").font(.caption).foregroundStyle(.white.opacity(0.6))
                } else {
                    Circle()
                        .fill(AngularGradient(colors: [Palette.accent, Color(UIColor(hex: 0x9A6CFF)), Palette.warn, Palette.accent], center: .center))
                        .frame(width: 30, height: 30)
                        .scaleEffect(pulse ? 1.08 : 0.94)
                    Text(statusText).font(.subheadline.weight(.semibold))
                    Spacer()
                    Waveform(levels: recorder.levels, tint: cancelArmed ? .red : .white)
                        .frame(width: 96, height: 30)
                }
            }
            .frame(height: 34)

            if !recorder.transcript.isEmpty {
                Text(recorder.transcript)
                    .font(recorder.phase == .saved ? .subheadline : .body)
                    .foregroundStyle(recorder.phase == .saved ? Color(UIColor(hex: 0xD9D6F0)) : .white)
                    .lineLimit(recorder.phase == .saved ? nil : 2)
                    .truncationMode(.head)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }

            if listening {
                Text(cancelArmed ? "松开取消" : "松开保存为记录 · 上移取消")
                    .font(.caption2)
                    .foregroundStyle(.white.opacity(0.55))
                    .frame(maxWidth: .infinity)
            }
            if case let .failed(message) = recorder.phase {
                Text(message).font(.footnote).foregroundStyle(.orange)
            }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Color.black, in: RoundedRectangle(cornerRadius: 30, style: .continuous))
        .shadow(color: .black.opacity(0.3), radius: 18, y: 8)
        .animation(.snappy, value: recorder.transcript)
        .animation(.snappy, value: recorder.phase)
        .accessibilityElement(children: .combine)
    }

    private var statusText: String {
        if cancelArmed { return "松开取消" }
        switch recorder.phase {
        case .listening: return "正在听…"
        case .cancelled: return "已取消"
        case .failed: return "无法录音"
        default: return ""
        }
    }
}

private struct Waveform: View {
    let levels: [CGFloat]
    var tint: Color

    var body: some View {
        HStack(alignment: .center, spacing: 2.5) {
            ForEach(levels.indices, id: \.self) { index in
                Capsule()
                    .fill(tint.opacity(0.55 + 0.45 * levels[index]))
                    .frame(width: 2.8, height: max(4, 30 * levels[index]))
            }
        }
        .animation(.linear(duration: 0.08), value: levels)
    }
}
