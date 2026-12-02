import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { jwtDecode } from 'jwt-decode';
import {
  decodeJWT,
  getUserIdFromToken,
  getUserInfoFromToken,
  isTokenExpired,
} from '../jwt';

vi.mock('jwt-decode', () => ({
  jwtDecode: vi.fn(),
}));

const mockedJwtDecode = vi.mocked(jwtDecode);

const validDecoded = {
  sub: 'user-123',
  email: 'test@example.com',
  username: 'testuser',
  admin: false,
  exp: Math.floor(Date.now() / 1000) + 3600, // 1 hour in the future
  iat: Math.floor(Date.now() / 1000),
  type: 'access',
};

describe('jwt utils', () => {
  beforeEach(() => {
    localStorage.clear();
    mockedJwtDecode.mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('decodeJWT', () => {
    it('returns the decoded token on success', () => {
      mockedJwtDecode.mockReturnValue(validDecoded);
      expect(decodeJWT('valid.token')).toEqual(validDecoded);
    });

    it('returns null and logs an error when decoding throws', () => {
      const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      mockedJwtDecode.mockImplementation(() => {
        throw new Error('invalid token');
      });
      expect(decodeJWT('bad.token')).toBeNull();
      expect(consoleSpy).toHaveBeenCalled();
    });
  });

  describe('getUserIdFromToken', () => {
    it('returns null when no token is stored', () => {
      expect(getUserIdFromToken()).toBeNull();
    });

    it('returns the sub claim when a valid token is stored', () => {
      localStorage.setItem('access_token', 'valid.token');
      mockedJwtDecode.mockReturnValue(validDecoded);
      expect(getUserIdFromToken()).toBe('user-123');
    });
  });

  describe('getUserInfoFromToken', () => {
    it('returns null when no token is stored', () => {
      expect(getUserInfoFromToken()).toBeNull();
    });

    it('returns the full decoded token when present', () => {
      localStorage.setItem('access_token', 'valid.token');
      mockedJwtDecode.mockReturnValue(validDecoded);
      expect(getUserInfoFromToken()).toEqual(validDecoded);
    });
  });

  describe('isTokenExpired', () => {
    it('returns true when decoding fails', () => {
      vi.spyOn(console, 'error').mockImplementation(() => {});
      mockedJwtDecode.mockImplementation(() => {
        throw new Error('invalid');
      });
      expect(isTokenExpired('bad.token')).toBe(true);
    });

    it('returns false for a token that has not expired', () => {
      mockedJwtDecode.mockReturnValue(validDecoded);
      expect(isTokenExpired('valid.token')).toBe(false);
    });

    it('returns true for a token whose exp is in the past', () => {
      mockedJwtDecode.mockReturnValue({
        ...validDecoded,
        exp: Math.floor(Date.now() / 1000) - 3600,
      });
      expect(isTokenExpired('expired.token')).toBe(true);
    });
  });
});
