-- Read-only. Identifies the open library and lists its tracks, for spotting duplicates.
on joined(theList)
	set AppleScript's text item delimiters to character id 31
	set t to theList as text
	set AppleScript's text item delimiters to ""
	return t
end joined

on run argv
	set RS to character id 30
	with timeout of 600 seconds
		tell application "Music"
			set lib to library playlist 1
			set n to count of tracks of lib
			set out to {version as text, persistent ID of lib, n as text, (count of user playlists) as text, player state as text}
			set listIds to {}
			repeat with x in (get every user playlist)
				set end of listIds to persistent ID of x
				set end of listIds to (count of tracks of x) as text
			end repeat
			repeat with x in (get every folder playlist)
				set end of listIds to persistent ID of x
				set end of listIds to (count of tracks of x) as text
			end repeat
			set head to my joined(out) & RS & my joined(name of every user playlist) & RS & my joined(listIds)
			if n is 0 then return head
			set allIds to persistent ID of every track of lib
			set allNames to name of every track of lib
			set allArtists to artist of every track of lib
			set allAlbums to album of every track of lib
			set allLens to duration of every track of lib
			set allClouds to cloud status of every track of lib
		end tell
	end timeout
	return head & RS & my joined(allIds) & RS & my joined(allNames) & RS & my joined(allArtists) & RS & my joined(allAlbums) & RS & my joined(allLens) & RS & my joined(allClouds)
end run
