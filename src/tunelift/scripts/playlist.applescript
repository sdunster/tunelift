-- argv: library ID, journal, source id, kind (folder|playlist), name, parent persistent ID or "", then track IDs in order.
-- Creates one new playlist. It never touches an existing one.
on logLine(journal, parts)
	set AppleScript's text item delimiters to character id 31
	set t to parts as text
	set AppleScript's text item delimiters to ""
	set f to open for access (POSIX file journal) with write permission
	try
		write (t & linefeed) to f starting at eof as «class utf8»
		close access f
	on error m number n
		close access f
		error m number n
	end try
end logLine

on run argv
	set {libId, journal, sourceId, theKind, theName, parentId} to items 1 thru 6 of argv
	set addedCount to 0
	with timeout of 600 seconds
		tell application "Music"
			if persistent ID of library playlist 1 is not libId then error "TUNELIFT-WRONG-LIBRARY"
			if theKind is "folder" then
				set p to make new folder playlist with properties {name:theName}
			else
				set p to make new user playlist with properties {name:theName}
			end if
			set pid to persistent ID of p
		end tell
		my logLine(journal, {"playlist-added", sourceId, pid})
		tell application "Music"
			if parentId is not "" then move p to (first folder playlist whose persistent ID is parentId)
			-- Music does not count a folder as a user playlist, and a folder has no songs to add.
			if theKind is not "folder" then set p to (first user playlist whose persistent ID is pid)
			repeat with i from 7 to (count of argv)
				set trackId to item i of argv
				try
					duplicate (first track of library playlist 1 whose persistent ID is trackId) to p
					set addedCount to addedCount + 1
				end try
			end repeat
		end tell
		my logLine(journal, {"playlist-done", sourceId, pid})
	end timeout
	return (addedCount as text)
end run
