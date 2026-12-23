"use client"
import * as React from "react"
import { useRouter } from "next/navigation"
import { Button } from "@/components/ui/Button"
import { Input } from "@/components/ui/Input"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card"
import { diffPreferences, patchPreferences } from "@/lib/preferences"
import { savers } from "@/lib/savers"
import { signOut } from "@/lib/signOut"

const SIGN_OUT_ERRORS = {
  session_ended: "Your session has ended. Sign in again to sign out everywhere.",
  failed: "Could not sign out. Please try again.",
  unreachable: "Could not reach the server. Please try again.",
}

function SignOut() {
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState("")
  const router = useRouter()

  const handleSignOut = async (everywhere: boolean) => {
    setBusy(true)
    setError("")
    const result = await signOut({
      everywhere,
      confirm: () => window.confirm(
        "You have unsaved text on this device. It stays here and will be saved when you sign in again. Sign out?"
      ),
    })
    if (result === "signed_out") {
      // Loading a new page would lose text that the browser refused to store.
      if (savers.hasUnstored()) router.push("/login")
      else window.location.assign("/login")
      return
    }
    if (result !== "cancelled") setError(SIGN_OUT_ERRORS[result])
    setBusy(false)
  }

  return (
    <Card className="glass-panel">
      <CardContent className="pt-6 space-y-4">
        <div className="flex flex-wrap gap-3">
          <Button variant="secondary" onClick={() => handleSignOut(false)} disabled={busy}>Sign out</Button>
          <Button variant="secondary" onClick={() => handleSignOut(true)} disabled={busy}>Sign out everywhere</Button>
        </div>
        {error && <p className="text-danger text-sm font-medium" role="alert">{error}</p>}
      </CardContent>
    </Card>
  )
}

export function ProfileSettings() {
  return (
    <div className="space-y-6">
      <ProfileDetails />
      <SignOut />
    </div>
  )
}

function ProfileDetails() {
  const [profile, setProfile] = React.useState({ name: "", email: "" })
  const [prefs, setPrefs] = React.useState<any>({})
  // As the server last had them from this page, so that a save sends only what was changed here.
  const loadedProfileRef = React.useRef(profile)
  const loadedPrefsRef = React.useRef<Record<string, unknown>>({})
  const [loading, setLoading] = React.useState(true)
  const [saving, setSaving] = React.useState(false)
  const [saveMessage, setSaveMessage] = React.useState("")
  const hideMessageRef = React.useRef<ReturnType<typeof setTimeout>>(undefined)

  React.useEffect(() => {
    fetch("/api/users/me")
      .then(res => res.json())
      .then(data => {
        if (!data.detail) {
           loadedProfileRef.current = { name: data.name || "", email: data.email || "" }
           loadedPrefsRef.current = data.preferences || {}
           setProfile(loadedProfileRef.current)
           setPrefs(loadedPrefsRef.current)
        }
        setLoading(false)
      })
      .catch(err => {
        console.error(err)
        setLoading(false)
      })
  }, [])

  /** Sends the name or email if edited. True when there was nothing to send or the server accepted it. */
  const saveProfile = async () => {
    const edited = profile
    const loaded = loadedProfileRef.current
    const changed = {
      ...(edited.name !== loaded.name && { name: edited.name }),
      ...(edited.email !== loaded.email && { email: edited.email }),
    }
    if (Object.keys(changed).length === 0) return true
    try {
      const res = await fetch("/api/users/me", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changed)
      })
      if (res.ok) loadedProfileRef.current = edited
      return res.ok
    } catch {
      return false
    }
  }

  const savePrefs = async () => {
    const edited = prefs
    const change = diffPreferences(loadedPrefsRef.current, edited)
    if (Object.keys(change.set).length === 0 && change.unset.length === 0) return true
    const ok = await patchPreferences(change)
    if (ok) loadedPrefsRef.current = edited
    return ok
  }

  const handleSave = async () => {
    setSaving(true)
    clearTimeout(hideMessageRef.current)
    setSaveMessage("")
    const [profileSaved, prefsSaved] = await Promise.all([saveProfile(), savePrefs()])
    setSaveMessage(profileSaved && prefsSaved ? "Profile updated successfully!" : "Failed to update profile.")
    hideMessageRef.current = setTimeout(() => setSaveMessage(""), 3000)
    setSaving(false)
  }

  if (loading) return <div className="text-gray-500 animate-pulse p-4">Loading profile...</div>

  return (
    <Card className="glass-panel">
      <CardHeader>
        <CardTitle className="text-xl">Profile Details</CardTitle>
        <p className="text-sm text-gray-500">Update your personal information.</p>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="space-y-2">
          <label className="text-sm font-medium text-gray-700 dark:text-gray-300">Name</label>
          <Input 
            value={profile.name} 
            onChange={(e) => setProfile({...profile, name: e.target.value})} 
            placeholder="Your Name" 
            className="w-full md:w-2/3"
          />
        </div>
        <div className="space-y-2">
          <label className="text-sm font-medium text-gray-700 dark:text-gray-300">Email Address</label>
          <Input 
            type="email" 
            value={profile.email} 
            onChange={(e) => setProfile({...profile, email: e.target.value})} 
            placeholder="you@example.com" 
            className="w-full md:w-2/3"
          />
        </div>
        <div className="space-y-2 pt-4 border-t border-black/5 dark:border-white/5">
          <label className="text-sm font-medium text-gray-700 dark:text-gray-300">Support resources region</label>
          <p className="text-xs text-gray-500">
            If an entry ever sounds like a crisis, the journal shows helplines for this region.
          </p>
          <select
            value={prefs?.support_region || "international"}
            onChange={(e) => setPrefs({ ...prefs, support_region: e.target.value })}
            aria-label="Support resources region"
            className="w-full md:w-2/3 rounded-xl border border-black/10 dark:border-white/10 bg-transparent p-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-primary/50 dark:bg-zinc-900"
          >
            <option value="international">International (findahelpline.com)</option>
            <option value="india">India</option>
            <option value="us">United States</option>
            <option value="uk">United Kingdom</option>
          </select>
          <Input
            value={prefs?.support_custom || ""}
            onChange={(e) => setPrefs({ ...prefs, support_custom: e.target.value })}
            placeholder="Optional: a personal contact or local helpline to show first"
            className="w-full md:w-2/3"
          />
        </div>
        <div className="pt-4 border-t border-black/5 dark:border-white/5 flex justify-end items-center">
          {saveMessage && <span className={`text-sm mr-4 ${saveMessage.includes('Failed') ? 'text-red-500' : 'text-green-500'} animate-in fade-in`}>{saveMessage}</span>}
          <Button onClick={handleSave} disabled={saving} className="px-6">
            {saving ? "Saving..." : "Save Changes"}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
