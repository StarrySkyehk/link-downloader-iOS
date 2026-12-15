#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

typedef NSString * _Nullable (^VDEncryptBlock)(NSString *plainB64);
typedef NSString * _Nullable (^VDDecryptBlock)(NSString *blobB64);
typedef BOOL (^VDJsAvailableBlock)(void);
typedef NSString * _Nullable (^VDJsEvaluateBlock)(NSString *code);
typedef NSString * (^VDMediaContainerBlock)(NSString *codec, NSInteger width, NSInteger height, double fps, BOOL hdr);
typedef void (^VDDownloadProgressBlock)(int64_t token, int64_t done, int64_t total, int64_t speed, NSString *stage);
typedef void (^VDDownloadRetryBlock)(int64_t token, NSString *text);
typedef BOOL (^VDTokenCancelledBlock)(int64_t token);
typedef BOOL (^VDParseNoteBlock)(int64_t token, NSString *text);
typedef NSString * _Nullable (^VDPageFetchBlock)(NSString *url, NSString *marks);
typedef NSString * _Nullable (^VDPageWatchBlock)(NSString *url, NSString *playJs);
typedef void (^VDCommentProgressBlock)(int64_t token, NSString *jsonStr);
typedef void (^VDCoreProgressBlock)(int64_t token, double progress);
typedef void (^VDOpenBrowserBlock)(NSString *url);
typedef BOOL (^VDTrashFileBlock)(NSString *path);

@interface PyBridgeRuntime : NSObject

+ (void)setEncryptHandler:(VDEncryptBlock)encrypt decryptHandler:(VDDecryptBlock)decrypt;
+ (void)setJsAvailableHandler:(VDJsAvailableBlock)available evaluateHandler:(VDJsEvaluateBlock)evaluate;
+ (void)setMediaContainerHandler:(VDMediaContainerBlock)handler;
+ (void)setDownloadProgressHandler:(VDDownloadProgressBlock)progress
                isCancelledHandler:(VDTokenCancelledBlock)cancelled
                      retryHandler:(nullable VDDownloadRetryBlock)retry;
+ (void)setParseNoteHandler:(nullable VDParseNoteBlock)handler;
+ (void)setPageFetchHandler:(nullable VDPageFetchBlock)fetch watchHandler:(nullable VDPageWatchBlock)watch;
+ (void)setCommentProgressHandler:(VDCommentProgressBlock)progress isCancelledHandler:(VDTokenCancelledBlock)cancelled;
+ (void)setCoreProgressHandler:(VDCoreProgressBlock)progress;
+ (void)setBrowserOpenerHandler:(VDOpenBrowserBlock)opener trashFileHandler:(VDTrashFileBlock)trash;

+ (BOOL)startRuntime:(NSError * _Nullable * _Nullable)error;
+ (BOOL)isReady;
+ (NSString *)dispatchModule:(NSString *)moduleName function:(NSString *)functionName argsJSON:(NSString *)argsJSON;

@end

NS_ASSUME_NONNULL_END
