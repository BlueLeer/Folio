import Foundation
import Vision
for name in CommandLine.arguments.dropFirst() {
 autoreleasepool {
  let req = VNRecognizeTextRequest()
  req.recognitionLanguages = ["zh-Hans", "en-US"]
  req.recognitionLevel = .accurate
  req.usesLanguageCorrection = false
  do {
   try VNImageRequestHandler(url: URL(fileURLWithPath:name)).perform([req])
   let lines:[[String:Any]] = (req.results ?? []).compactMap { obs in
    guard let v=obs.topCandidates(1).first else{return nil}
    let b=obs.boundingBox
    return ["text":v.string, "score":v.confidence,"box":[b.minX,1-b.maxY,b.width,b.height]]
   }
   print(String(data:try JSONSerialization.data(withJSONObject:lines),encoding:.utf8)!)
  } catch {print("[]")}
 }
}
