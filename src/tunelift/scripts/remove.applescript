-- argv: library ID, journal, kind (track|playlist), then persistent IDs that TuneLift itself created.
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
	set {libId, journal, theKind} to items 1 thru 3 of argv
	set removedCount to 0
	with timeout of 600 seconds
		tell application "Music"
			if persistent ID of library playlist 1 is not libId then error "TUNELIFT-WRONG-LIBRARY"
		end tell
		repeat with i from 4 to (count of argv)
			set pid to item i of argv
			tell application "Music"
				if theKind is "track" then
					set found to (every track of library playlist 1 whose persistent ID is pid)
				else
					set found to (every user playlist whose persistent ID is pid)
					if (count of found) is 0 then
						set found to (every folder playlist whose persistent ID is pid)
						-- Deleting a folder deletes what is in it, so keep one that still holds anything.
						repeat with x in ((every user playlist) & (every folder playlist))
							try
								if persistent ID of (parent of x) is pid then set found to {}
							end try
						end repeat
					end if
				end if
				if (count of found) is 1 then
					delete (item 1 of found)
					set removedCount to removedCount + 1
					my logLine(journal, {"removed", theKind, pid})
				end if
			end tell
		end repeat
	end timeout
	return (removedCount as text)
end run
