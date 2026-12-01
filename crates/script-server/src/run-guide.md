Run async JavaScript on macOS. Use a supplied windowId or listWindows({bundleId}).
return await ui.inspect({windowId}) gives all rows in small windows, role counts and samples in larger ones, and a snapshot handle. Query with await ui.read({snapshot,role,name,text,within,limit}) (filters optional). Use {windowId} for live rows or {target} for a branch. Beyond a truncated tree, iterate for await (const row of ui.children({target:parent.target})) and read row.name.
Compare revisions with ui.diff(a,b,{role}).changes, where a and b are handles from await ui.capture({windowId}). Loop locally and return the evidence requested.
Use await performUIAction({target,action:"AXPress"}) on observed controls. Confirm the effect. ui.flow automates this loop with a postcondition per action; see help("flow").
await observeScreen({target:{windowId}}) attaches a PNG. Optional crop:{x,y,width,height} uses window-local points. pointer({windowId,path:[[x,y],...],buttons:[0]}) uses desktop points.
return help() lists topics. saveAs stores successful code for await saved("name",args). Each run allows 60 seconds.
