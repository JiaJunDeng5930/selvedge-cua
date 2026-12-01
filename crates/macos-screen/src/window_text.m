#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
#import <CoreGraphics/CoreGraphics.h>

// Synchronous, window-scoped OCR. The caller owns the RGBA storage until
// performRequests returns, and receives one malloc-owned UTF-8 string.
char *selvedge_window_text(const uint8_t *pixels, uint32_t width, uint32_t height,
                           char *error, size_t capacity) {
    @autoreleasepool {
        CGDataProviderRef provider = CGDataProviderCreateWithData(NULL, pixels,
            (size_t)width * height * 4, NULL);
        CGColorSpaceRef color = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGImageRef image = provider && color ? CGImageCreate(width, height, 8, 32,
            (size_t)width * 4, color, kCGImageAlphaLast | kCGBitmapByteOrder32Big,
            provider, NULL, false, kCGRenderingIntentDefault) : NULL;
        if (provider) CGDataProviderRelease(provider);
        if (color) CGColorSpaceRelease(color);
        if (!image) {
            snprintf(error, capacity, "Could not construct the window image");
            return NULL;
        }
        VNRecognizeTextRequest *request = [[VNRecognizeTextRequest alloc] init];
        request.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        if (@available(macOS 13.0, *)) request.automaticallyDetectsLanguage = YES;
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:image options:@{}];
        NSError *failure = nil;
        BOOL success = [handler performRequests:@[request] error:&failure];
        CGImageRelease(image);
        if (!success) {
            snprintf(error, capacity, "%s", failure.localizedDescription.UTF8String ?: "Text recognition failed");
            return NULL;
        }
        NSMutableArray<NSString *> *lines = [NSMutableArray array];
        for (VNRecognizedTextObservation *line in request.results) {
            VNRecognizedText *best = [line topCandidates:1].firstObject;
            if (best.string.length) [lines addObject:best.string];
        }
        char *result = strdup([lines componentsJoinedByString:@"\n"].UTF8String);
        if (!result) snprintf(error, capacity, "Could not allocate recognized text");
        return result;
    }
}

void selvedge_free_window_text(char *text) { free(text); }
