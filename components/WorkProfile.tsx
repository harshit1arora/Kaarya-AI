"use client";
import { createContext } from "react";
import type { Profile } from "@/lib/professions";

export const GuestPractice = createContext(false);
export const WorkProfile = createContext<Profile | null>(null);
