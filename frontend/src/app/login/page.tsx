"use client"
import { useRouter } from "next/navigation"
import { SignInForm } from "@/components/auth/SignInForm"

export default function LoginPage() {
  const router = useRouter()
  return (
    <SignInForm
      onSignedIn={() => {
        router.push('/')
        router.refresh()
      }}
    />
  )
}
