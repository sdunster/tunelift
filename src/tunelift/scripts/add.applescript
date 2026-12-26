-- argv: library persistent ID, batch file, journal file.
-- The batch is records split by RS; each is fields split by US: item id, action, target, key, value, ...
-- action "add": target is a file path. action "update": target is a persistent ID that we added before.
-- Every added track is journalled before anything else can go wrong, so it can always be undone.
on splitText(t, d)
	set AppleScript's text item delimiters to d
	set parts to text items of t
	set AppleScript's text item delimiters to ""
	return parts
end splitText

on logLine(journal, parts)
	set AppleScript's text item delimiters to character id 31
	set t to (parts as text)
	set AppleScript's text item delimiters to {return, linefeed}
	set bits to text items of t
	set AppleScript's text item delimiters to " "
	set t to bits as text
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

on makeDate(v)
	set p to my splitText(v, "-")
	set d to current date
	set day of d to 1
	set year of d to (item 1 of p) as integer
	set month of d to (item 2 of p) as integer
	set day of d to (item 3 of p) as integer
	set time of d to (item 4 of p) as integer
	return d
end makeDate

on setField(t, k, v)
	set theDate to missing value
	if k is "played date" or k is "skipped date" then set theDate to my makeDate(v)
	-- Unchanged values are skipped: each edit makes Music rewrite the file.
	considering case
	tell application "Music"
		if k is "name" then
			if name of t is not v then set name of t to v
		else if k is "artist" then
			if artist of t is not v then set artist of t to v
		else if k is "album" then
			if album of t is not v then set album of t to v
		else if k is "album artist" then
			if album artist of t is not v then set album artist of t to v
		else if k is "composer" then
			if composer of t is not v then set composer of t to v
		else if k is "genre" then
			if genre of t is not v then set genre of t to v
		else if k is "sort name" then
			if sort name of t is not v then set sort name of t to v
		else if k is "sort artist" then
			if sort artist of t is not v then set sort artist of t to v
		else if k is "sort album" then
			if sort album of t is not v then set sort album of t to v
		else if k is "sort album artist" then
			if sort album artist of t is not v then set sort album artist of t to v
		else if k is "sort composer" then
			if sort composer of t is not v then set sort composer of t to v
		else if k is "comment" then
			if comment of t is not v then set comment of t to v
		else if k is "grouping" then
			if grouping of t is not v then set grouping of t to v
		else if k is "lyrics" then
			if lyrics of t is not v then set lyrics of t to v
		else if k is "work" then
			if work of t is not v then set work of t to v
		else if k is "movement" then
			if movement of t is not v then set movement of t to v
		else if k is "movement number" then
			if movement number of t is not (v as integer) then set movement number of t to (v as integer)
		else if k is "movement count" then
			if movement count of t is not (v as integer) then set movement count of t to (v as integer)
		else if k is "year" then
			if year of t is not (v as integer) then set year of t to (v as integer)
		else if k is "track count" then
			if track count of t is not (v as integer) then set track count of t to (v as integer)
		else if k is "track number" then
			if track number of t is not (v as integer) then set track number of t to (v as integer)
		else if k is "disc count" then
			if disc count of t is not (v as integer) then set disc count of t to (v as integer)
		else if k is "disc number" then
			if disc number of t is not (v as integer) then set disc number of t to (v as integer)
		else if k is "bpm" then
			if bpm of t is not (v as integer) then set bpm of t to (v as integer)
		else if k is "compilation" then
			if compilation of t is not true then set compilation of t to true
		else if k is "disabled" then
			if enabled of t is not false then set enabled of t to false
		else if k is "rating" then
			if rating of t is not (v as integer) then set rating of t to (v as integer)
		else if k is "favorited" then
			set «property pLov» of t to true
		else if k is "played count" then
			if played count of t is not (v as integer) then set played count of t to (v as integer)
		else if k is "skipped count" then
			if skipped count of t is not (v as integer) then set skipped count of t to (v as integer)
		else if k is "played date" then
			set played date of t to theDate
		else if k is "skipped date" then
			set skipped date of t to theDate
		else if k is "start ms" then
			set start of t to ((v as integer) / 1000)
		else if k is "finish ms" then
			set finish of t to ((v as integer) / 1000)
		else
			error "unknown field " & k
		end if
	end tell
	end considering
end setField

on run argv
	set {libId, batchPath, journal} to argv
	set batch to read (POSIX file batchPath) as «class utf8»
	with timeout of 600 seconds
		tell application "Music"
			if persistent ID of library playlist 1 is not libId then error "TUNELIFT-WRONG-LIBRARY"
		end tell
		repeat with rec in my splitText(batch, character id 30)
			set f to my splitText(rec as text, character id 31)
			set itemId to item 1 of f
			set target to item 3 of f
			try
				if item 2 of f is "add" then
					set theFile to (POSIX file target) as alias
					tell application "Music"
						set t to add theFile to library playlist 1
						set pid to persistent ID of t
					end tell
					my logLine(journal, {"added", itemId, pid})
				else
					set pid to target
				end if
				tell application "Music" to set t to (first track of library playlist 1 whose persistent ID is pid)
				set triesLeft to 30
				repeat with i from 4 to (count of f) by 2
					set k to item i of f
					-- Music refuses edits while it is still processing a file it has just added.
					repeat
						try
							my setField(t, k, item (i + 1) of f)
							exit repeat
						on error m
							if triesLeft is 0 then
								my logLine(journal, {"warning", itemId, k & ": " & m})
								exit repeat
							end if
							set triesLeft to triesLeft - 1
							delay 0.5
						end try
					end repeat
				end repeat
				my logLine(journal, {"done", itemId, pid})
			on error m number n
				my logLine(journal, {"failed", itemId, m & " (" & n & ")"})
				if n is -1743 or n is -600 or n is -609 then error m number n
			end try
		end repeat
	end timeout
	return "ok"
end run
