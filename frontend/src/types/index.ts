export interface Email {
  id: number;
  gmail_message_id: string;
  subject: string;
  sender: string;
  received_at: string | null;
  classification: string;
  priority: string;
  status: string;
  company_id: number | null;
  deadline_date: string | null;
  body_preview?: string;
  extracted_data?: Record<string, any>;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface EmailListResponse {
  total: number;
  skip: number;
  limit: number;
  emails: Email[];
}

export interface ApplicationChannel {
  id: number;
  email_id: number;
  channel_type: string;
  platform_name: string;
  status: string;
  confirmation_timestamp: string | null;
  reminder_date: string | null;
  reminder_time: string | null;
  reminder_advance_minutes: number | null;
  notes: string | null;
  dual_portal: boolean;
  portal_url: string | null;
  form_url: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface Deadline {
  id: number;
  email_id: number;
  deadline_date: string;
  assessment_date: string | null;
  interview_date: string | null;
  reminder_sent: boolean;
  reminder_advance_minutes: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface Company {
  id: number;
  name: string;
  domain: string | null;
  portal_type: string | null;
  portal_url: string | null;
  contact_email: string | null;
  notes: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface DigestPreview {
  total: number;
  by_priority: Record<string, number>;
  by_category: Record<string, number>;
  upcoming_deadlines: Array<{
    id: number;
    subject: string;
    deadline: string;
    priority: string;
  }>;
  generated_at: string;
}

export interface ApiError {
  detail: string;
}