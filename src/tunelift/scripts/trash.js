// argv: file paths. Moves each to the Trash, where it can be recovered. Returns the ones that could not be moved.
ObjC.import('Foundation')
function run(argv) {
  const fm = $.NSFileManager.defaultManager
  return argv.filter(p => !fm.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(p), null, null)).join('\x1e')
}
