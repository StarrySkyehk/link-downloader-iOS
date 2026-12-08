import SwiftUI

/// "Spark Drop" (星芒落点) logo mark: 12-ray clay orange starburst whose bottom ray
/// elongates into a download drop tip.
struct SparkView: View {
    var size: CGFloat = 24
    var busy: Bool = false
    @Environment(\.palette) private var P

    @State private var angle: Double = 0
    @State private var pulse: Bool = false

    var body: some View {
        Canvas { ctx, canvasSize in
            let w = canvasSize.width
            let h = canvasSize.height
            let cx = w / 2
            let cy = h * 0.45
            let baseLen = min(w, h) * 0.36
            let innerR = min(w, h) * 0.12
            let strokeW = max(1.6, min(w, h) * 0.088)

            // 11 standard starburst rays
            let angles: [Double] = [
                -90, -60, -30, 0, 30, 60,
                120, 150, 180, 210, 240,
            ]
            for (idx, deg) in angles.enumerated() {
                let rad = deg * .pi / 180
                let lenFactor: CGFloat = (idx % 2 == 0) ? 1.0 : 0.78
                let r1 = innerR
                let r2 = baseLen * lenFactor * (busy && pulse ? 0.92 : 1.0)
                var p = Path()
                p.move(to: CGPoint(x: cx + cos(rad) * r1, y: cy + sin(rad) * r1))
                p.addLine(to: CGPoint(x: cx + cos(rad) * r2, y: cy + sin(rad) * r2))
                ctx.stroke(p, with: .color(P.brand), style: StrokeStyle(lineWidth: strokeW, lineCap: .round))
            }

            // Elongated bottom ray forming a clean downward arrow/drop stem
            let downTop = cy + innerR
            let downTip = h * 0.92
            var stem = Path()
            stem.move(to: CGPoint(x: cx, y: downTop))
            stem.addLine(to: CGPoint(x: cx, y: downTip))
            ctx.stroke(stem, with: .color(P.brand), style: StrokeStyle(lineWidth: strokeW, lineCap: .round))

            // Arrowhead chevron at bottom tip
            let wing = min(w, h) * 0.15
            var arrow = Path()
            arrow.move(to: CGPoint(x: cx - wing, y: downTip - wing))
            arrow.addLine(to: CGPoint(x: cx, y: downTip))
            arrow.addLine(to: CGPoint(x: cx + wing, y: downTip - wing))
            ctx.stroke(arrow, with: .color(P.brand), style: StrokeStyle(lineWidth: strokeW, lineCap: .round, lineJoin: .round))
        }
        .frame(width: size, height: size)
        .rotationEffect(.degrees(busy ? angle : 0))
        .scaleEffect(busy && pulse ? 0.94 : 1.0)
        .onAppear { startAnimIfNeeded() }
        .onChange(of: busy) { _ in startAnimIfNeeded() }
    }

    private func startAnimIfNeeded() {
        if busy {
            angle = 0
            withAnimation(.linear(duration: 2.2).repeatForever(autoreverses: false)) {
                angle = 360
            }
            withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) {
                pulse = true
            }
        } else {
            withAnimation(.easeOut(duration: 0.25)) {
                angle = 0
                pulse = false
            }
        }
    }
}
