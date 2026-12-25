// Cut, colour-grade and join a Reel with Apple's own engine, so iPhone HDR stays HDR (HLG + Dolby
// Vision) the way the phone's own exports are.
//
// Usage: assemble <shots.txt> <out_dir> [saturation] [vibrance] [exposure]
//   shots.txt: one shot per line, "<clip path>|<start s>|<duration s>[|<exposure offset, stops>]"
//   (the optional 4th field adds to the global exposure for that shot only, e.g. -0.5 = half a stop darker)
//   -> <out_dir>/01.mp4, 02.mp4, ... (each shot) and <out_dir>/joined.mp4 (the Reel's picture)
//   saturation 1.0 = unchanged, vibrance 0 = unchanged, exposure in stops (0 = unchanged)
//
// Two passes. Each shot is graded on its own first: Core Image grading takes a single video track,
// and iPhone and drone clips (different rotation flags and frame rates) in one track froze the
// export. The graded shots (now all upright, 30 fps, HLG) are then re-encoded together in one export.
// Joining them by copying looked fine to ffmpeg but blinked black at every cut on Apple players: each
// shot carried its own encoder settings while the file only stores the first shot's.
import AVFoundation
import CoreImage

let args = CommandLine.arguments
guard args.count >= 3 else {
    print("usage: assemble <shots.txt> <out_dir> [saturation] [vibrance] [exposure]")
    exit(2)
}
let parts = URL(fileURLWithPath: args[2])
let saturation = args.count > 3 ? Double(args[3])! : 1.4
let vibrance = args.count > 4 ? Double(args[4])! : 0.25
let exposure = args.count > 5 ? Double(args[5])! : 0.2
let fps: Int32 = 30
let frame = CMTime(value: 1, timescale: fps)

let shots = try! String(contentsOfFile: args[1], encoding: .utf8)
    .split(separator: "\n").map { $0.split(separator: "|", omittingEmptySubsequences: false).map(String.init) }
    .filter { $0.count == 3 || $0.count == 4 }
func shotEV(_ i: Int) -> Double { shots[i].count > 3 ? exposure + (Double(shots[i][3]) ?? 0) : exposure }
var shotEnds: [CMTime] = []                         // one-pass: composition time where each shot ends

func run(_ export: AVAssetExportSession) -> Bool {
    let done = DispatchSemaphore(value: 0)
    export.exportAsynchronously { done.signal() }
    done.wait()
    if export.status != .completed {
        print("export failed: \(export.error?.localizedDescription ?? "unknown")")
        return false
    }
    return true
}

func frames(_ seconds: String) -> CMTime {
    CMTime(value: CMTimeValue((Double(seconds)! * Double(fps)).rounded()), timescale: fps)
}

// Every shot is rendered at one size, the first shot's upright size, so 1080p and 4K clips (two
// phones, a phone plus a drone) join cleanly: smaller clips are scaled up, bigger ones down, and a
// slightly different shape is filled and centre-cropped.
func uprightSize(_ path: String) -> CGSize {
    let t = AVURLAsset(url: URL(fileURLWithPath: path)).tracks(withMediaType: .video).first!
    let r = CGRect(origin: .zero, size: t.naturalSize).applying(t.preferredTransform)
    return CGSize(width: abs(r.width).rounded(), height: abs(r.height).rounded())
}
let target = uprightSize(shots[0][0])

func grade(_ source: CIImage, _ ev: Double) -> CIImage {
    let ext = source.extent
    let k = max(target.width / ext.width, target.height / ext.height)
    let fit = CGAffineTransform(translationX: -ext.minX, y: -ext.minY)
        .concatenating(CGAffineTransform(scaleX: k, y: k))
        .concatenating(CGAffineTransform(translationX: (target.width - ext.width * k) / 2,
                                         y: (target.height - ext.height * k) / 2))
    var img = source.transformed(by: fit).clampedToExtent()
    if ev != 0 { img = img.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: ev]) }
    if vibrance != 0 { img = img.applyingFilter("CIVibrance", parameters: ["inputAmount": vibrance]) }
    img = img.applyingFilter("CIColorControls", parameters: [kCIInputSaturationKey: saturation])
    return img.cropped(to: CGRect(origin: .zero, size: target))
}

func hlgComposition(_ asset: AVAsset) -> AVMutableVideoComposition {
    let video = AVMutableVideoComposition(asset: asset) { request in
        let i = shotEnds.firstIndex(where: { CMTimeCompare(request.compositionTime, $0) < 0 }) ?? max(0, shots.count - 1)
        request.finish(with: grade(request.sourceImage, shotEV(i)), context: nil)
    }
    video.renderSize = target
    video.frameDuration = frame
    video.sourceTrackIDForFrameTiming = kCMPersistentTrackID_Invalid
    video.colorPrimaries = AVVideoColorPrimaries_ITU_R_2020
    video.colorTransferFunction = AVVideoTransferFunction_ITU_R_2100_HLG
    video.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_2020
    return video
}

try? FileManager.default.removeItem(at: parts)
try! FileManager.default.createDirectory(at: parts, withIntermediateDirectories: true)

// One pass when every clip has the same size and rotation (all from one phone, the usual case):
// cut, grade and encode the whole Reel in a single export -> <out_dir>/joined.mp4. Copying separately
// encoded shots end to end blinked black at every cut on Apple players (each shot had its own encoder
// settings, the file stores only the first), so a single encode is the default.
// keep the assets alive: a track whose asset has been released can't be inserted (-12780)
let srcAssets = shots.map { AVURLAsset(url: URL(fileURLWithPath: $0[0])) }
let srcTracks = srcAssets.map { $0.tracks(withMediaType: .video).first }
if srcTracks.contains(where: { $0 == nil }) {
    print("no video in one of the clips")
    exit(1)
}
let shape = { (t: AVAssetTrack) in "\(t.naturalSize) \(t.preferredTransform.a) \(t.preferredTransform.b) \(t.nominalFrameRate.rounded())" }
if Set(srcTracks.map { shape($0!) }).count == 1 && ProcessInfo.processInfo.environment["REELAGENT_PER_SHOT"] == nil {
    let comp = AVMutableComposition()
    let track = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
    var at = CMTime.zero
    for (s, src) in zip(shots, srcTracks.map { $0! }) {
        let start = frames(s[1])
        let dur = CMTimeMinimum(frames(s[2]), CMTimeSubtract(src.timeRange.duration, start))
        try! track.insertTimeRange(CMTimeRange(start: CMTimeAdd(src.timeRange.start, start), duration: dur), of: src, at: at)
        at = CMTimeAdd(at, dur)
        shotEnds.append(at)
    }
    track.preferredTransform = srcTracks[0]!.preferredTransform
    let out = parts.appendingPathComponent("joined.mp4")
    let export = AVAssetExportSession(asset: comp, presetName: AVAssetExportPresetHEVCHighestQuality)!
    export.outputURL = out
    export.outputFileType = .mp4
    export.videoComposition = hlgComposition(comp)
    export.shouldOptimizeForNetworkUse = true
    if !run(export) { exit(1) }
    print(String(format: "one pass: %d shots, %.2fs -> %@", shots.count, at.seconds, out.path))
    exit(0)
}

// Mixed sources (a phone plus a drone, two phones): each shot cut + graded on its own
// -> <out_dir>/NN.mp4 (upright, 30 fps, HLG, all the same size); build.py joins them
try? FileManager.default.removeItem(at: parts)
try! FileManager.default.createDirectory(at: parts, withIntermediateDirectories: true)

var partURLs: [URL] = []
for (i, s) in shots.enumerated() {
    let asset = AVURLAsset(url: URL(fileURLWithPath: s[0]))
    guard let src = asset.tracks(withMediaType: .video).first else {
        print("no video in \(s[0])")
        exit(1)
    }
    let start = frames(s[1])                      // whole frames, so every shot is the planned length
    let dur = CMTimeMinimum(frames(s[2]), CMTimeSubtract(src.timeRange.duration, start))
    let comp = AVMutableComposition()
    let track = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
    try! track.insertTimeRange(CMTimeRange(start: CMTimeAdd(src.timeRange.start, start), duration: dur), of: src, at: .zero)
    track.preferredTransform = src.preferredTransform   // iPhone and drone clips are stored sideways

    let video = AVMutableVideoComposition(asset: comp) { request in
        let ext = request.sourceImage.extent
        let k = max(target.width / ext.width, target.height / ext.height)
        let fit = CGAffineTransform(translationX: -ext.minX, y: -ext.minY)
            .concatenating(CGAffineTransform(scaleX: k, y: k))
            .concatenating(CGAffineTransform(translationX: (target.width - ext.width * k) / 2,
                                             y: (target.height - ext.height * k) / 2))
        var img = request.sourceImage.transformed(by: fit).clampedToExtent()
        let ev = shotEV(i)
        if ev != 0 {
            img = img.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: ev])
        }
        if vibrance != 0 {
            img = img.applyingFilter("CIVibrance", parameters: ["inputAmount": vibrance])
        }
        img = img.applyingFilter("CIColorControls", parameters: [kCIInputSaturationKey: saturation])
        request.finish(with: img.cropped(to: CGRect(origin: .zero, size: target)), context: nil)
    }
    video.renderSize = target
    video.frameDuration = frame                   // drones shoot 60 fps; the Reel is 30
    video.sourceTrackIDForFrameTiming = kCMPersistentTrackID_Invalid
    // output HLG (BT.2020) for every shot, SDR drone clips included, so they join cleanly
    video.colorPrimaries = AVVideoColorPrimaries_ITU_R_2020
    video.colorTransferFunction = AVVideoTransferFunction_ITU_R_2100_HLG
    video.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_2020

    let out = parts.appendingPathComponent(String(format: "%02d.mp4", i + 1))
    guard let export = AVAssetExportSession(asset: comp, presetName: AVAssetExportPresetHEVCHighestQuality) else {
        print("export session failed")
        exit(1)
    }
    export.outputURL = out
    export.outputFileType = .mp4
    export.videoComposition = video
    if !run(export) {
        print("shot \(i + 1): \(s[0])")
        exit(1)
    }
    partURLs.append(out)
}

// join the graded shots in one more export, one track per shot (shots from different cameras can't
// share a track), so the Reel is a single continuous encode
let partAssets = partURLs.map { AVURLAsset(url: $0) }
let joined = AVMutableComposition()
var at = CMTime.zero
var instructions: [AVMutableVideoCompositionInstruction] = []
for asset in partAssets {
    let src = asset.tracks(withMediaType: .video).first!
    let t = joined.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
    try! t.insertTimeRange(src.timeRange, of: src, at: at)
    let ins = AVMutableVideoCompositionInstruction()
    ins.timeRange = CMTimeRange(start: at, duration: src.timeRange.duration)
    ins.layerInstructions = [AVMutableVideoCompositionLayerInstruction(assetTrack: t)]
    instructions.append(ins)
    at = CMTimeAdd(at, src.timeRange.duration)
}
let cuts = AVMutableVideoComposition()
cuts.instructions = instructions
cuts.renderSize = target
cuts.frameDuration = frame
cuts.colorPrimaries = AVVideoColorPrimaries_ITU_R_2020
cuts.colorTransferFunction = AVVideoTransferFunction_ITU_R_2100_HLG
cuts.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_2020
let out = parts.appendingPathComponent("joined.mp4")
let join = AVAssetExportSession(asset: joined, presetName: AVAssetExportPresetHEVCHighestQuality)!
join.outputURL = out
join.outputFileType = .mp4
join.videoComposition = cuts
join.shouldOptimizeForNetworkUse = true
if !run(join) { exit(1) }
print(String(format: "graded %d shots, %.2fs -> %@  saturation %.2f, vibrance %.2f, exposure %.2f",
             partURLs.count, at.seconds, out.path, saturation, vibrance, exposure))
