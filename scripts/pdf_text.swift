import Foundation
import PDFKit

guard CommandLine.arguments.count >= 2 else {
    FileHandle.standardError.write(Data("missing PDF path\n".utf8))
    exit(2)
}

let path = CommandLine.arguments[1]
let url = URL(fileURLWithPath: path)
guard let document = PDFDocument(url: url) else {
    FileHandle.standardError.write(Data("unable to open PDF\n".utf8))
    exit(3)
}

var pages: [String] = []
for index in 0..<document.pageCount {
    pages.append(document.page(at: index)?.string ?? "")
}

let attributes = document.documentAttributes ?? [:]
let title = attributes[PDFDocumentAttribute.titleAttribute] as? String ?? ""
let author = attributes[PDFDocumentAttribute.authorAttribute] as? String ?? ""
let rawDate = attributes[PDFDocumentAttribute.creationDateAttribute]
let dateFormatter = ISO8601DateFormatter()
let published = rawDate as? Date
let publishedText = published.map { dateFormatter.string(from: $0) } ?? ""

let payload: [String: Any] = [
    "title": title,
    "author": author,
    "published_at": publishedText,
    "page_count": document.pageCount,
    "pages": pages,
]

let data = try JSONSerialization.data(withJSONObject: payload, options: [])
FileHandle.standardOutput.write(data)
