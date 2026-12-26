-- Read-only. argv: persistent IDs. Returns what Music now holds for each.
on run argv
	set US to character id 31
	set out to {}
	with timeout of 600 seconds
		repeat with pid in argv
			set loc to ""
			tell application "Music"
				set found to (every track of library playlist 1 whose persistent ID is (pid as text))
				if (count of found) is 0 then
					set end of out to (pid as text) & US & "missing"
				else
					set t to item 1 of found
					set {n, a, b, r, c} to {name of t, artist of t, album of t, rating of t, played count of t}
					try
						set loc to location of t
					end try
				end if
			end tell
			if (count of found) > 0 then
				try
					set loc to POSIX path of loc
				on error
					set loc to ""
				end try
				set end of out to (pid as text) & US & "present" & US & n & US & a & US & b & US & r & US & c & US & loc
			end if
		end repeat
	end timeout
	set AppleScript's text item delimiters to character id 30
	set t to out as text
	set AppleScript's text item delimiters to ""
	return t
end run
